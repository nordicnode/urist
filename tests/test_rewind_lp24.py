"""LP-24 rewind handling (2026-11-30): the diary + season tracker
keep the old run's future after a rewind.

The voiding itself landed on the LP-8 track (diary.void_entries_after);
this track wires it into the daemon so a rewind actually triggers it:

1. ``Daemon._check_rewind_from_status`` — compares the fort's clock
   against the diary's last entry and the season records, voids
   both sides independently, and resets + re-seeds the season
   tracker when season records were voided. Runs at daemon start
   (status-only collect) and on every planner tick (full collect);
   both are idempotent and a no-op on a forward run.
2. ``history.void_season_records_after`` — deletes season records
   past the fort's season, plus a COMPLETE record for the current
   season (a complete record is written only when the fort leaves
   a season, so one for the current season is always stale — and
   keeping it would block the real complete write forever, since
   a complete record is never overwritten). A partial record for
   the current season is kept: it self-heals on the next write.
3. ``diary.last_entry_date`` — the diary's latest entry date, or
   None when there is none usable. Only calendar-valid dates
   count, so a corrupt heading cannot trigger a void.

Live shape pinned here (verified read-only against the live state
dir): the fort rewound to 129-04-22 — 22nd of Hematite, i.e. SUMMER,
not Spring as the LP-24 gap row first said — while diary.md held
entries 129-04-23 to 129-07-02 and history held complete Spring,
Summer and Autumn 129 records. The void therefore takes the Summer
complete record too, not only Autumn.
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import diary
from dfagent_harness.clock import absolute_tick
from dfagent_harness.daemon import Daemon, DaemonConfig
from dfagent_harness.history import (
    build_season_record,
    read_season_record,
    void_season_records_after,
    write_season_record,
)

# year_tick for 129-04-22 (month 4, day 22): 3*33600 + 21*1200.
TICK_129_04_22 = 126000
# year_tick for 129-06-15 (month 6, day 15): 5*33600 + 14*1200.
TICK_129_06_15 = 184800
# year_tick for 129-07-03 (month 7, day 3): 6*33600 + 2*1200.
TICK_129_07_03 = 204000


def _diary_text(entries):
    out = ("# Diary of Erushtathtat\n\n"
           "One entry per in-game day, written by the fort's "
           "overseer.\n\n")
    for date, words, body in entries:
        out += f"## {date} — {words}\n\n{body}\n\n"
    return out


def _diary_fixture(d):
    """The live stale shape: entries through the rewind date plus
    the run-A future past it."""
    entries = [
        ("129-04-21", "21st of Hematite, 129", "Old day."),
        ("129-04-22", "22nd of Hematite, 129", "Rewind day."),
        ("129-04-23", "23rd of Hematite, 129", "Run A day."),
        ("129-07-02", "2nd of Limestone, 129", "Run A last day."),
    ]
    Path(d, "diary.md").write_text(_diary_text(entries))
    return d


def _season_fixture(d):
    """The live stale shape: complete Spring, Summer and Autumn
    129 records (the fort rewound to 129-04-22 is in Summer)."""
    for season in ("Spring", "Summer", "Autumn"):
        write_season_record(
            Path(d), build_season_record(129, season))
    return d


def _journal_kinds(daemon):
    return [e["kind"] for e in daemon.journal.recent_events(limit=50)]


def _journal_events(daemon):
    """(kind, detail) rows, for tests that read the message too."""
    return [(e["kind"], e["detail"])
            for e in daemon.journal.recent_events(limit=50)]


class TestLastEntryDate(unittest.TestCase):
    def test_missing_diary_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(diary.last_entry_date(d))

    def test_no_entries_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "diary.md").write_text(
                "# Diary of Erushtathtat\n\nNo entries yet.\n")
            self.assertIsNone(diary.last_entry_date(d))

    def test_latest_not_last_in_file(self):
        with tempfile.TemporaryDirectory() as d:
            _diary_fixture(d)
            # Entries are out of file order after a backfill; the
            # latest date wins, not the last line.
            self.assertEqual(diary.last_entry_date(d), "129-07-02")

    def test_non_padded_heading_normalised(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "diary.md").write_text(_diary_text([
                ("129-4-2", "2nd of Hematite, 129", "Sloppy day."),
            ]))
            self.assertEqual(diary.last_entry_date(d), "129-04-02")

    def test_invalid_dates_only_are_none(self):
        # A corrupt heading (month 13, day 29, year 0) must not
        # trigger a void on a forward run.
        with tempfile.TemporaryDirectory() as d:
            Path(d, "diary.md").write_text(_diary_text([
                ("129-13-01", "???, 129", "Bad month."),
                ("129-04-29", "29th of Hematite, 129", "Bad day."),
                ("0-04-01", "1st of Hematite, 0", "Bad year."),
            ]))
            self.assertIsNone(diary.last_entry_date(d))

    def test_invalid_dates_ignored_beside_valid(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "diary.md").write_text(_diary_text([
                ("129-04-22", "22nd of Hematite, 129", "Real day."),
                ("129-13-99", "???, 129", "Corrupt heading."),
            ]))
            self.assertEqual(diary.last_entry_date(d), "129-04-22")


class TestVoidSeasonRecordsAfter(unittest.TestCase):
    def test_voids_later_and_current_complete_keeps_earlier(self):
        with tempfile.TemporaryDirectory() as d:
            _season_fixture(d)
            # 129-04-22 is Summer: Spring (earlier) stays, Summer
            # complete (current season, stale) and Autumn go.
            voided = void_season_records_after(d, 129, "Summer")
            self.assertEqual(voided, [(129, "Summer"),
                                      (129, "Autumn")])
            self.assertIsNotNone(
                read_season_record(Path(d), 129, "Spring"))
            self.assertIsNone(
                read_season_record(Path(d), 129, "Summer"))
            self.assertIsNone(
                read_season_record(Path(d), 129, "Autumn"))
            # Both files go for each voided season.
            for stem in ("129-summer", "129-autumn"):
                self.assertFalse(Path(d, "history", stem + ".json")
                                 .exists())
                self.assertFalse(Path(d, "history", stem + ".md")
                                 .exists())
            self.assertTrue(Path(d, "history", "129-spring.json")
                            .exists())

    def test_keeps_current_season_partial(self):
        with tempfile.TemporaryDirectory() as d:
            write_season_record(
                Path(d), build_season_record(
                    129, "Spring", partial=True, tick_end=50000))
            write_season_record(
                Path(d), build_season_record(
                    129, "Summer", partial=True, tick_end=150000))
            voided = void_season_records_after(d, 129, "Summer")
            self.assertEqual(voided, [])
            self.assertTrue(
                read_season_record(Path(d), 129,
                                   "Summer")["partial"])

    def test_voids_later_years(self):
        with tempfile.TemporaryDirectory() as d:
            write_season_record(
                Path(d), build_season_record(129, "Autumn"))
            write_season_record(
                Path(d), build_season_record(130, "Spring"))
            voided = void_season_records_after(d, 129, "Summer")
            self.assertEqual(voided, [(129, "Autumn"),
                                      (130, "Spring")])

    def test_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            _season_fixture(d)
            void_season_records_after(d, 129, "Summer")
            self.assertEqual(
                void_season_records_after(d, 129, "Summer"), [])

    def test_missing_history_dir_voids_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(
                void_season_records_after(d, 129, "Summer"), [])

    def test_bad_year_or_season_raises(self):
        with tempfile.TemporaryDirectory() as d:
            _season_fixture(d)
            for bad_year, bad_season in (
                    (0, "Summer"), (-1, "Summer"),
                    ("129", "Summer"), (True, "Summer"),
                    (None, "Summer"), (129, "summer"),
                    (129, "Fall"), (129, None), (129, 3)):
                with self.subTest(year=bad_year, season=bad_season):
                    with self.assertRaises((TypeError, ValueError)):
                        void_season_records_after(
                            d, bad_year, bad_season)
            # Nothing was voided by the refused calls.
            self.assertIsNotNone(
                read_season_record(Path(d), 129, "Autumn"))

    def test_corrupt_file_raises_and_voids_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            _season_fixture(d)
            Path(d, "history", "129-autumn.json").write_text(
                "{not json")
            with self.assertRaises(ValueError):
                void_season_records_after(d, 129, "Summer")
            # Fail safe: the listing failed to validate, so
            # nothing was deleted — not even the valid records.
            self.assertIsNotNone(
                read_season_record(Path(d), 129, "Spring"))
            self.assertTrue(
                Path(d, "history", "129-summer.json").exists())


class TestCheckRewindFromStatus(unittest.TestCase):
    def _daemon(self, tmp):
        return Daemon(config=DaemonConfig(), state_dir=Path(tmp))

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _status(self, year, year_tick):
        return {"year": year, "year_tick": year_tick}

    def test_rewind_voids_diary_and_seasons_and_reseeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            _diary_fixture(tmp)
            _season_fixture(tmp)
            daemon = self._daemon(tmp)
            # The stale seed: the tracker holds a season the fort
            # has not reached in this timeline.
            daemon._season_tracker.seed(129, "Autumn")
            report = daemon._check_rewind_from_status(
                self._status(129, TICK_129_04_22))
            self.assertEqual(report["fort_date"], "129-04-22")
            self.assertEqual(report["fort_season"], "Summer")
            self.assertEqual(report["voided_diary"],
                             ["129-04-23", "129-07-02"])
            self.assertEqual(report["voided_seasons"],
                             [(129, "Summer"), (129, "Autumn")])
            text = Path(tmp, "diary.md").read_text()
            self.assertIn("## 129-04-21", text)
            self.assertIn("## 129-04-22", text)
            self.assertNotIn("## 129-04-23", text)
            self.assertNotIn("## 129-07-02", text)
            self.assertNotIn("Run A day.", text)
            self.assertIn("entries after 129-04-22 were voided",
                          text)
            self.assertIn("fort rewound to the 129-04-22 save",
                          text)
            self.assertIsNotNone(
                read_season_record(Path(tmp), 129, "Spring"))
            self.assertIsNone(
                read_season_record(Path(tmp), 129, "Summer"))
            self.assertIsNone(
                read_season_record(Path(tmp), 129, "Autumn"))
            # No surviving partial: the tracker is reset, not
            # left holding the stale Autumn seed.
            self.assertIsNone(
                daemon._season_tracker.current_key())
            self.assertIn("rewind_void", _journal_kinds(daemon))
            self._close(daemon)

    def test_rewind_clears_the_old_timeline_caches(self):
        # R2-23: every cache built on the void timeline goes. Each
        # one is re-derived on its own next tick or time gate, so a
        # snapshot taken right after the reload must not name the
        # old fort's site, trade plan, moods or ghosts.
        with tempfile.TemporaryDirectory() as tmp:
            _diary_fixture(tmp)
            _season_fixture(tmp)
            daemon = self._daemon(tmp)
            daemon._placement_cache = {"depot": [{"pos": [40, 40, 175]}]}
            daemon._sites_cache = {"workshop": [{"pos": [50, 50, 175]}]}
            daemon._moods_cache = {"moods": [{"unit_id": 1}]}
            daemon._thread_reach_cache = {"threads": []}
            daemon._trading_cache = {"depot": {"id": 12},
                                     "agreement_plan": {"requests": []}}
            daemon._nobles_cache = (1234, {"manager": 5409})
            daemon._ghosts_cache = [{"unit_id": 7}]
            daemon._flood_connectivity_cache = {(1, 1): True}
            daemon._last_http_snapshot = {"tick": 999, "text": "old"}
            daemon._last_full_state = {"status": {"year": 129}}
            daemon._depot_plan = {"buildable": True}
            daemon._depot_plan_at = 123.0
            daemon._farm_plan = {"plots": []}
            daemon._farm_plan_at = 124.0
            daemon._item_values_goods = [{"id": 1}]
            daemon._item_values_at = 125.0
            daemon._score_ctx = object()
            daemon._season_start = {"drink": 10}
            daemon.server = type("S", (), {"spatial_cache": {
                "areas": {"areas": [1]}, "scan": {"x": 1},
                "survey": {"y": 2}}})()
            report = daemon._check_rewind_from_status(
                self._status(129, TICK_129_04_22))
            cleared = report["caches_cleared"]
            for name in ("placement_cache", "sites_cache",
                         "moods_cache", "thread_reach_cache",
                         "trading_cache", "nobles_cache",
                         "ghosts_cache", "flood_connectivity_cache",
                         "last_http_snapshot"):
                self.assertIn(name, cleared)
            self.assertIsNone(daemon._placement_cache)
            self.assertIsNone(daemon._sites_cache)
            self.assertIsNone(daemon._moods_cache)
            self.assertIsNone(daemon._thread_reach_cache)
            self.assertIsNone(daemon._trading_cache)
            self.assertIsNone(daemon._last_http_snapshot)
            self.assertEqual(daemon._nobles_cache, (0, None))
            self.assertEqual(daemon._ghosts_cache, [])
            self.assertEqual(daemon._flood_connectivity_cache, {})
            self.assertEqual(daemon._placement_cache_at, 0.0)
            self.assertEqual(daemon._sites_cache_at, 0.0)
            for name in ("last_full_state", "depot_plan",
                         "depot_plan_at", "farm_plan", "farm_plan_at",
                         "item_values_goods", "item_values_at",
                         "score_ctx", "season_start",
                         "spatial_cache"):
                self.assertIn(name, cleared)
            self.assertIsNone(daemon._last_full_state)
            self.assertIsNone(daemon._depot_plan)
            self.assertEqual(daemon._depot_plan_at, 0.0)
            self.assertIsNone(daemon._farm_plan)
            self.assertEqual(daemon._farm_plan_at, 0.0)
            self.assertIsNone(daemon._item_values_goods)
            self.assertEqual(daemon._item_values_at, float("-inf"))
            self.assertEqual(daemon.server.spatial_cache,
                             {"areas": None, "scan": None,
                              "survey": None})
            row = [d for k, d in _journal_events(daemon)
                   if k == "rewind_void"][-1]
            self.assertIn("cleared caches", row)
            self.assertIn("placement_cache", row)
            self._close(daemon)

    def test_forward_run_keeps_the_caches(self):
        # A forward run voids nothing, so the caches stay: clearing
        # them would throw away a good site or trade plan every
        # tick's check.
        with tempfile.TemporaryDirectory() as tmp:
            _diary_fixture(tmp)
            write_season_record(
                Path(tmp), build_season_record(129, "Spring"))
            daemon = self._daemon(tmp)
            placement = {"depot": [{"pos": [40, 40, 175]}]}
            daemon._placement_cache = placement
            daemon._trading_cache = {"depot": {"id": 12}}
            daemon._last_http_snapshot = {"tick": 999}
            report = daemon._check_rewind_from_status(
                self._status(129, TICK_129_07_03))
            self.assertEqual(report["voided_diary"], [])
            self.assertEqual(report["voided_seasons"], [])
            self.assertNotIn("caches_cleared", report)
            self.assertEqual(daemon._placement_cache, placement)
            self.assertEqual(daemon._trading_cache, {"depot": {"id": 12}})
            self.assertEqual(daemon._last_http_snapshot, {"tick": 999})
            self._close(daemon)

    def test_empty_caches_cleared_is_named_none(self):
        # A rewind with nothing cached still voids and still says so,
        # so the journal row is never ambiguous.
        with tempfile.TemporaryDirectory() as tmp:
            _diary_fixture(tmp)
            _season_fixture(tmp)
            daemon = self._daemon(tmp)
            report = daemon._check_rewind_from_status(
                self._status(129, TICK_129_04_22))
            self.assertEqual(report["caches_cleared"], [])
            row = [d for k, d in _journal_events(daemon)
                   if k == "rewind_void"][-1]
            self.assertIn("cleared caches none", row)
            self._close(daemon)


    def test_clock_rewind_without_voids_still_clears_caches(self):
        # R2-23: a rewind that voids no diary/season record (none
        # exist yet) still abandons the timeline the caches
        # describe. The backward clock alone must trigger the drop.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._trading_cache = {"depot": {"id": 12}}
            daemon._last_full_state = {"status": {}}
            first = daemon._check_rewind_from_status(
                self._status(129, TICK_129_07_03))
            self.assertFalse(first["rewound"])
            self.assertNotIn("caches_cleared", first)
            self.assertIsNotNone(daemon._trading_cache)
            report = daemon._check_rewind_from_status(
                self._status(129, TICK_129_04_22))
            self.assertTrue(report["rewound"])
            self.assertEqual(report["voided_diary"], [])
            self.assertEqual(report["voided_seasons"], [])
            self.assertIn("trading_cache", report["caches_cleared"])
            self.assertIn("last_full_state",
                          report["caches_cleared"])
            self.assertIsNone(daemon._trading_cache)
            self.assertIsNone(daemon._last_full_state)
            self.assertIn("rewind_void", _journal_kinds(daemon))
            # Idempotent: the same clock again is not a rewind.
            again = daemon._check_rewind_from_status(
                self._status(129, TICK_129_04_22))
            self.assertFalse(again["rewound"])
            self._close(daemon)

    def test_forward_run_is_a_noop(self):
        with tempfile.TemporaryDirectory() as tmp:
            _diary_fixture(tmp)
            # A realistic forward state at 129-07-03 (Autumn):
            # Spring and Summer complete, Autumn only partial —
            # a complete Autumn record here would itself be a
            # stale rewind leftover, not a forward state.
            write_season_record(
                Path(tmp), build_season_record(129, "Spring"))
            write_season_record(
                Path(tmp), build_season_record(129, "Summer"))
            write_season_record(
                Path(tmp), build_season_record(
                    129, "Autumn", partial=True, tick_end=202800))
            daemon = self._daemon(tmp)
            daemon._season_tracker.seed(129, "Summer")
            before = Path(tmp, "diary.md").read_text()
            report = daemon._check_rewind_from_status(
                self._status(129, TICK_129_07_03))
            self.assertEqual(report["voided_diary"], [])
            self.assertEqual(report["voided_seasons"], [])
            self.assertEqual(Path(tmp, "diary.md").read_text(),
                             before)
            self.assertTrue(
                read_season_record(Path(tmp), 129,
                                   "Autumn")["partial"])
            self.assertEqual(daemon._season_tracker.current_key(),
                             (129, "Summer"))
            self.assertNotIn("rewind_void", _journal_kinds(daemon))
            self._close(daemon)

    def test_same_day_is_a_noop(self):
        # The fort on the diary's last entry date is not a
        # rewind: the entry for that date is kept by design.
        with tempfile.TemporaryDirectory() as tmp:
            _diary_fixture(tmp)
            daemon = self._daemon(tmp)
            report = daemon._check_rewind_from_status(
                self._status(129, TICK_129_07_03 - 1200))
            self.assertEqual(report["voided_diary"], [])
            self.assertEqual(report["voided_seasons"], [])
            self._close(daemon)

    def test_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            _diary_fixture(tmp)
            _season_fixture(tmp)
            daemon = self._daemon(tmp)
            daemon._check_rewind_from_status(
                self._status(129, TICK_129_04_22))
            second = daemon._check_rewind_from_status(
                self._status(129, TICK_129_04_22))
            self.assertEqual(second["voided_diary"], [])
            self.assertEqual(second["voided_seasons"], [])
            text = Path(tmp, "diary.md").read_text()
            self.assertEqual(
                text.count("entries after 129-04-22 were voided"),
                1)
            self._close(daemon)

    def test_season_only_rewind(self):
        # Diary writes were skipped while the seasons completed,
        # so the diary shows no rewind — the season side still
        # voids on its own comparison.
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "diary.md").write_text(_diary_text([
                ("129-04-22", "22nd of Hematite, 129", "Old day."),
            ]))
            _season_fixture(tmp)
            daemon = self._daemon(tmp)
            report = daemon._check_rewind_from_status(
                self._status(129, TICK_129_06_15))
            self.assertEqual(report["fort_date"], "129-06-15")
            self.assertEqual(report["fort_season"], "Summer")
            self.assertEqual(report["voided_diary"], [])
            # Summer is the current season and its complete
            # record is stale (written when run A left Summer);
            # Autumn is past the fort entirely.
            self.assertEqual(report["voided_seasons"],
                             [(129, "Summer"), (129, "Autumn")])
            text = Path(tmp, "diary.md").read_text()
            self.assertIn("## 129-04-22", text)
            self.assertNotIn("were voided", text)
            self._close(daemon)

    def test_diary_only_rewind(self):
        with tempfile.TemporaryDirectory() as tmp:
            _diary_fixture(tmp)
            daemon = self._daemon(tmp)
            report = daemon._check_rewind_from_status(
                self._status(129, TICK_129_04_22))
            self.assertEqual(report["voided_diary"],
                             ["129-04-23", "129-07-02"])
            self.assertEqual(report["voided_seasons"], [])
            self._close(daemon)

    def test_malformed_status_table(self):
        # Untrusted input (a Lua JSON section): anything
        # malformed returns None and voids nothing, never raises.
        bad = [
            {},
            None,
            "garbage",
            [],
            {"year": "129", "year_tick": TICK_129_04_22},
            {"year": 129},
            {"year_tick": TICK_129_04_22},
            {"year": True, "year_tick": TICK_129_04_22},
            {"year": 129, "year_tick": True},
            {"year": 129, "year_tick": -1},
            {"year": 129, "year_tick": 403200},
            {"year": 0, "year_tick": 0},
            {"year": 129.5, "year_tick": TICK_129_04_22},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            _diary_fixture(tmp)
            _season_fixture(tmp)
            daemon = self._daemon(tmp)
            for status in bad:
                with self.subTest(status=status):
                    self.assertIsNone(
                        daemon._check_rewind_from_status(status))
            text = Path(tmp, "diary.md").read_text()
            self.assertIn("## 129-07-02", text)
            self.assertIsNotNone(
                read_season_record(Path(tmp), 129, "Autumn"))
            self.assertNotIn("rewind_void", _journal_kinds(daemon))
            self._close(daemon)

    def test_corrupt_history_blocks_only_seasons(self):
        with tempfile.TemporaryDirectory() as tmp:
            _diary_fixture(tmp)
            _season_fixture(tmp)
            Path(tmp, "history", "129-autumn.json").write_text(
                "{not json")
            daemon = self._daemon(tmp)
            report = daemon._check_rewind_from_status(
                self._status(129, TICK_129_04_22))
            # The diary side still voided; the season side failed
            # safe and said so, instead of raising.
            self.assertEqual(report["voided_diary"],
                             ["129-04-23", "129-07-02"])
            self.assertEqual(report["voided_seasons"], [])
            kinds = _journal_kinds(daemon)
            self.assertIn("rewind_void", kinds)
            self.assertIn("rewind_error", kinds)
            self.assertTrue(
                Path(tmp, "history", "129-summer.json").exists())
            self._close(daemon)

    def test_tracker_reseeds_from_surviving_partial(self):
        with tempfile.TemporaryDirectory() as tmp:
            _diary_fixture(tmp)
            write_season_record(
                Path(tmp), build_season_record(
                    129, "Spring", partial=True, tick_end=50000))
            write_season_record(
                Path(tmp), build_season_record(129, "Summer"))
            write_season_record(
                Path(tmp), build_season_record(129, "Autumn"))
            daemon = self._daemon(tmp)
            daemon._season_tracker.seed(129, "Autumn")
            daemon._check_rewind_from_status(
                self._status(129, TICK_129_04_22))
            # The stale Autumn seed is gone; the surviving Spring
            # partial seeds instead, so its season still closes
            # on the first Summer observe.
            self.assertEqual(daemon._season_tracker.current_key(),
                             (129, "Spring"))
            self._close(daemon)


class _FakeClient:
    """Minimal DFHackClient stand-in for the start-time check:
    get_version + run_lua_json only."""

    def __init__(self, status=None, fail=False):
        self._status = status
        self._fail = fail

    def get_version(self):
        return {"version": "fake"}

    def run_lua_json(self, code, timeout=30.0):
        if self._fail:
            raise RuntimeError("RPC down")
        return {"ok": True, "section": "status",
                "status": self._status}


class TestCheckRewindAtStart(unittest.TestCase):
    def _daemon(self, tmp):
        return Daemon(config=DaemonConfig(), state_dir=Path(tmp))

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def test_start_check_voids(self):
        with tempfile.TemporaryDirectory() as tmp:
            _diary_fixture(tmp)
            _season_fixture(tmp)
            daemon = self._daemon(tmp)
            daemon.client = _FakeClient(
                {"year": 129, "year_tick": TICK_129_04_22})
            start_tick = daemon._check_rewind_at_start()
            # The start check returns the fort's absolute tick —
            # the death backfill's not-future bound.
            self.assertEqual(
                start_tick, absolute_tick(129, TICK_129_04_22))
            text = Path(tmp, "diary.md").read_text()
            self.assertNotIn("## 129-07-02", text)
            self.assertIsNone(
                read_season_record(Path(tmp), 129, "Autumn"))
            self.assertIn("rewind_void", _journal_kinds(daemon))
            self._close(daemon)

    def test_start_check_defers_on_rpc_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            _diary_fixture(tmp)
            _season_fixture(tmp)
            daemon = self._daemon(tmp)
            daemon.client = _FakeClient(fail=True)
            self.assertIsNone(daemon._check_rewind_at_start())
            text = Path(tmp, "diary.md").read_text()
            self.assertIn("## 129-07-02", text)
            self.assertIsNotNone(
                read_season_record(Path(tmp), 129, "Autumn"))
            self.assertIn("rewind_deferred",
                          _journal_kinds(daemon))
            self._close(daemon)

    def test_start_check_defers_on_bad_clock(self):
        with tempfile.TemporaryDirectory() as tmp:
            _diary_fixture(tmp)
            daemon = self._daemon(tmp)
            daemon.client = _FakeClient({"year": 129})
            self.assertIsNone(daemon._check_rewind_at_start())
            text = Path(tmp, "diary.md").read_text()
            self.assertIn("## 129-07-02", text)
            self.assertIn("rewind_deferred",
                          _journal_kinds(daemon))
            self._close(daemon)

    def test_start_check_no_client_is_noop(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = None
            self.assertIsNone(daemon._check_rewind_at_start())
            self.assertEqual(_journal_kinds(daemon), [])
            self._close(daemon)


class TestPollerClockRewind(unittest.TestCase):
    """R2-23 poller half (live 2026-12-12, scratch :134): the
    daemon survived a DF relaunch on the pristine save with the
    loop paused — fort rewound tick 113546 -> 101323 (year 125),
    /v1/status followed the poller to 101323 but /v1/snapshot
    kept serving the void 113546 snapshot (age 64.5 s, inside
    its 600 s max age) and the detector diffed the rewound
    state against the future baseline, journaling 13 spurious
    new_arrival rows (units 5488, 5489, ... present in the
    rewound save, absent from the future sample). The poller
    now detects the backward clock, resets the detector to a
    fresh baseline, and calls the daemon's rewind check before
    the diff."""

    def _state(self, year, year_tick, wildlife=()):
        return {
            "status": {"year": year, "year_tick": year_tick,
                       "paused": True,
                       "focus": "dwarfmode/Default",
                       "save_dir": "r223-clean"},
            "units": {"citizens": [], "hostiles": [],
                      "wildlife": [{"id": uid, "name": f"unit {uid}",
                                    "race": "CAT", "kind": "wildlife",
                                    "role": None, "pos": [1, 2, 3]}
                                   for uid in wildlife],
                      "visitors": [], "livestock": []},
            "jobs": {"list": [], "count": 0},
            "reports": {"announcements": [], "combat": []},
        }

    def _poller(self, calls):
        from unittest import mock
        from dfagent_harness.events import EventBus, EventPoller
        return EventPoller(
            client=mock.Mock(), bus=EventBus(),
            fort_name="r223-clean",
            on_clock_rewind=lambda status: calls.append(status))

    def _poll(self, poller, state):
        from unittest import mock
        observe = mock.Mock()
        observe.collect.return_value = state
        with mock.patch("dfagent_harness.ui.get_focus",
                        return_value={"ok": True,
                                      "focus": "dwarfmode/Default"}), \
                mock.patch("dfagent_harness.actions.get_paused",
                           return_value=True):
            return poller._poll_once_locked(observe=observe)

    def test_backward_clock_resets_and_calls_daemon(self):
        calls = []
        poller = self._poller(calls)
        self._poll(poller, self._state(125, 113546))
        published = self._poll(
            poller, self._state(125, 101323,
                                wildlife=(5488, 5489, 5492)))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["year_tick"], 101323)
        # No spurious arrivals for units present in the rewound
        # save, and the detector baseline is the rewound state.
        self.assertEqual(
            [e for e in published if e["type"] == "new_arrival"],
            [])
        self.assertEqual(poller.detector.arrivals, [])
        self.assertEqual(
            poller.detector._prev["status"]["year_tick"], 101323)

    def test_forward_and_new_year_wrap_are_not_rewinds(self):
        calls = []
        poller = self._poller(calls)
        self._poll(poller, self._state(125, 403199))
        # New Year wrap: year_tick 403199 -> 10, year 125 -> 126
        # is forward in absolute ticks, never a rewind.
        self._poll(poller, self._state(126, 10))
        self._poll(poller, self._state(126, 1200))
        self.assertEqual(calls, [])

    def test_malformed_clock_resets_nothing(self):
        calls = []
        poller = self._poller(calls)
        self._poll(poller, self._state(125, 113546))
        bad = self._state(125, 101323)
        bad["status"] = {"paused": True,
                         "focus": "dwarfmode/Default",
                         "save_dir": "r223-clean"}
        self._poll(poller, bad)
        self.assertEqual(calls, [])

    def test_failing_callback_does_not_kill_poll(self):
        calls = []
        poller = self._poller(calls)
        poller.on_clock_rewind = lambda status: 1 / 0
        self._poll(poller, self._state(125, 113546))
        published = self._poll(poller, self._state(125, 101323))
        self.assertIsInstance(published, list)
        self.assertEqual(
            poller.detector._prev["status"]["year_tick"], 101323)

    def test_rewind_clears_tick_watch(self):
        # /v1/health named the void absolute tick 50513546
        # (125 * 403200 + 113546) after the reload; the cache
        # drop now resets the tick-watch with the snapshot.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = Daemon(config=DaemonConfig(),
                            state_dir=Path(tmp))
            daemon._last_http_snapshot = {"tick": 113546}
            daemon._tw_last_tick = 50513546
            daemon._tw_guard_engaged = True
            daemon._tw_guard_frozen_tick = 50513546
            first = daemon._check_rewind_from_status(
                {"year": 125, "year_tick": 113546})
            self.assertFalse(first["rewound"])
            report = daemon._check_rewind_from_status(
                {"year": 125, "year_tick": 101323})
            self.assertTrue(report["rewound"])
            self.assertIn("last_http_snapshot",
                          report["caches_cleared"])
            self.assertIn("tick_watch", report["caches_cleared"])
            self.assertIsNone(daemon._last_http_snapshot)
            self.assertIsNone(
                daemon.tick_watch_status()["last_tick"])
            self.assertFalse(
                daemon.tick_watch_status()["guard_engaged"])
            daemon.journal.close()
            daemon.store.close()


if __name__ == "__main__":
    unittest.main()
