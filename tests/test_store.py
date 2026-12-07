"""Offline tests for the State Store (world.db, design §9).

No game needed: the Store is plain SQLite. Tests cover the
snapshot baseline, areas/survey versioning, the 7-day trend slope
+ days-remaining, unit history, and the death diagnosis.
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.store import (Store, diagnose_death,  # noqa: E402
                                   TICKS_PER_DAY)


class TestStoreSnapshots(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_snapshot_round_trip_and_hash(self):
        h = self.store.record_snapshot(1200, "units",
                                       "Units: 10 citizens.")
        got = self.store.get_snapshot("units")
        self.assertEqual(got["tick"], 1200)
        self.assertEqual(got["hash"], h)
        self.assertEqual(got["text"], "Units: 10 citizens.")
        # Overwrite: the new text wins.
        self.store.record_snapshot(2400, "units",
                                   "Units: 11 citizens.")
        got = self.store.get_snapshot("units")
        self.assertEqual(got["tick"], 2400)
        self.assertNotEqual(got["hash"], h)

    def test_missing_snapshot_is_none(self):
        self.assertIsNone(self.store.get_snapshot("nope"))


class TestStoreAreasSurvey(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_areas_replace(self):
        areas = [{"id": "area_0001", "name": "Surface",
                  "kind": "surface",
                  "bbox": {"x0": 0, "y0": 0, "z0": 167,
                           "x1": 191, "y1": 191, "z1": 181},
                  "purpose": "the embark surface",
                  "blocks": 585, "description": "The Surface."}]
        self.store.record_areas(1200, areas,
                                {"area_0001": ["area_0002"]})
        got = self.store.get_areas()
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["name"], "Surface")
        self.assertEqual(got[0]["connections"], ["area_0002"])
        self.assertEqual(got[0]["summary"]["blocks"], 585)
        # A second derivation replaces the set.
        self.store.record_areas(2400, [], {})
        self.assertEqual(self.store.get_areas(), [])

    def test_survey_versioned_by_kind(self):
        h = self.store.record_survey(1200, "water",
                                     {"total": 6602})
        got = self.store.get_survey("water")
        self.assertEqual(got["tick"], 1200)
        self.assertEqual(got["data"], {"total": 6602})
        self.assertEqual(got["hash"], h)
        self.assertFalse(got["stale"])
        self.assertIsNone(self.store.get_survey("magma"))


class TestStoreTrends(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _sample_drink(self, values, start_tick=0):
        # One sample per in-game day, falling steadily.
        for i, v in enumerate(values):
            self.store.sample_trend(start_tick + i * TICKS_PER_DAY,
                                    "drink", v)

    def test_burn_rate_linear_fall(self):
        # Drink falls 2/day for 7 days: 20, 18, ..., 8.
        self._sample_drink([20, 18, 16, 14, 12, 10, 8])
        tick = 6 * TICKS_PER_DAY
        rate = self.store.burn_rate("drink", tick)
        self.assertIsNotNone(rate)
        self.assertAlmostEqual(rate, 2.0, places=2)
        # 8 units left at 2/day = 4 days remaining.
        days = self.store.days_remaining("drink", tick)
        self.assertAlmostEqual(days, 4.0, places=2)

    def test_burn_rate_rising_is_negative(self):
        self._sample_drink([8, 10, 12, 14, 16, 18, 20])
        tick = 6 * TICKS_PER_DAY
        rate = self.store.burn_rate("drink", tick)
        self.assertAlmostEqual(rate, -2.0, places=2)
        # Rising stock: no days-remaining (it is not running out).
        self.assertIsNone(self.store.days_remaining("drink", tick))

    def test_burn_rate_needs_two_samples(self):
        self.store.sample_trend(0, "drink", 20)
        self.assertIsNone(self.store.burn_rate("drink", 0))
        self.assertIsNone(self.store.days_remaining("drink", 0))

    def test_burn_rate_uses_last_seven_days(self):
        # Falls 2/day for 3 days, then flat for 7 days: the 7-day
        # window (days 3..9) is entirely flat, so the rate is ~0
        # even though the stock fell earlier.
        values = [20, 18, 16, 16, 16, 16, 16, 16, 16, 16]
        self._sample_drink(values)
        tick = 9 * TICKS_PER_DAY
        rate = self.store.burn_rate("drink", tick)
        self.assertIsNotNone(rate)
        self.assertAlmostEqual(rate, 0.0, places=1)

    def test_days_remaining_uses_current_value(self):
        # The last trend sample is stale by definition (a previous
        # day). After a reload it can be a zero from a dead timeline
        # while the real stock is positive — days_remaining must
        # use the CURRENT snapshot value, never the stale sample.
        # Verified live 2026-11-27: the last sample was 0.0 (the
        # drink-0 timeline) while the real stock was 39, and the
        # model was told "0.0 days left".
        # Drink falls 2/day for 7 days and ends at 0.
        self._sample_drink([12, 10, 8, 6, 4, 2, 0])
        tick = 6 * TICKS_PER_DAY
        # Without a current value the stale zero gives 0.0 (the
        # old behaviour, kept for callers with no snapshot).
        self.assertEqual(self.store.days_remaining("drink", tick),
                         0.0)
        # With the current snapshot value (39) the answer is
        # positive, never 0.0.
        days = self.store.days_remaining("drink", tick, current=39.0)
        self.assertGreater(days, 0)
        self.assertAlmostEqual(days, 39.0 / 2.0, places=1)

    def test_burn_rate_ignores_future_samples(self):
        # Samples from a LATER tick belong to a dead timeline (a
        # reload moved the clock backwards). They must not pollute
        # the rate at the current tick.
        self._sample_drink([20, 18, 16, 14, 12, 10, 8])
        # A dead-timeline sample far in the future (drink 0).
        self.store.sample_trend(100 * TICKS_PER_DAY, "drink", 0)
        tick = 6 * TICKS_PER_DAY
        rate = self.store.burn_rate("drink", tick)
        self.assertIsNotNone(rate)
        self.assertAlmostEqual(rate, 2.0, places=2)

    def test_clear_trends(self):
        self._sample_drink([20, 18, 16])
        self.assertEqual(len(self.store.trend_samples("drink")), 3)
        self.store.clear_trends()
        self.assertEqual(self.store.trend_samples("drink"), [])

    def test_latest_sample_tick_max_across_metrics(self):
        # Table 4 row 1: the gate must see ANY metric's sample,
        # not drink's alone.
        self.assertIsNone(self.store.latest_sample_tick())
        self.store.sample_trend(1200, "food", 25)
        self.assertEqual(self.store.latest_sample_tick(), 1200)
        self.store.sample_trend(2400, "drink", 20)
        self.assertEqual(self.store.latest_sample_tick(), 2400)
        self.store.sample_trend(3600, "wood", 100)
        self.assertEqual(self.store.latest_sample_tick(), 3600)

    def test_clear_timeline_drops_history_and_deaths(self):
        # Table 4 row 8: a reload kills the whole timeline.
        self._sample_drink([20, 18])
        self.store.record_unit_history(
            1200, 42, pos=[97, 97, 175], job="Mine")
        self.store.record_death(1200, 43, "died of thirst")
        self.store.clear_timeline()
        self.assertEqual(self.store.trend_samples("drink"), [])
        self.assertEqual(self.store.unit_history(42), [])
        self.assertEqual(self.store.deaths(), [])

    def test_earliest_unit_z(self):
        # Table 5 row 8: the embark level is the lowest citizen z
        # at the earliest sampled tick.
        self.assertIsNone(self.store.earliest_unit_z())
        self.store.record_unit_history(
            1200, 42, pos=[97, 97, 178], job="Mine")
        self.store.record_unit_history(
            1200, 43, pos=[51, 33, 175], job="Mine")
        self.store.record_unit_history(
            2400, 42, pos=[97, 97, 160], job="Mine")
        # A miner dug down by the second day — the earliest tick
        # still pins the embark level, not the mine.
        self.assertEqual(self.store.earliest_unit_z(), 175)

    def test_earliest_unit_z_none_after_clear_timeline(self):
        # LP-10: the wipe that re-pins the surface — after
        # clear_timeline the store has no earliest sample at all,
        # so the pin must come from the live buildings instead.
        self.store.record_unit_history(
            1200, 42, pos=[97, 97, 170], job="Mine")
        self.assertEqual(self.store.earliest_unit_z(), 170)
        self.store.clear_timeline()
        self.assertIsNone(self.store.earliest_unit_z())


class TestStoreUnitHistoryDeaths(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_unit_history_round_trip(self):
        self.store.record_unit_history(
            1200, 42, pos=[97, 97, 175], job="Drink",
            hunger=1000, thirst=5000, sleepiness=2000,
            stress=0, wounds=[])
        self.store.record_unit_history(
            2400, 42, pos=[97, 97, 175], job="Eat",
            hunger=500, thirst=1000, sleepiness=3000,
            stress=0, wounds=[])
        rows = self.store.unit_history(42)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["job"], "Drink")
        self.assertEqual(rows[1]["thirst"], 1000)
        self.assertEqual(rows[0]["pos"], [97, 97, 175])

    def test_unit_history_goal_and_skills_round_trip(self):
        # Goals and notable skills are personal, not stats: a
        # dwarf's goal ("Create Great Artwork") and their best
        # skills ride in the sample and come back out the same.
        self.store.record_unit_history(
            1200, 42, job="Miner",
            goal={"type": 4, "name": "Create Great Artwork"},
            skills=[{"skill": "MINING", "rating": "Adequate",
                     "rating_num": 2, "experience": 0},
                    {"skill": "DANCE", "rating": "Adequate",
                     "rating_num": 2, "experience": 0}])
        rows = self.store.unit_history(42)
        self.assertEqual(rows[0]["goal"],
                         {"type": 4, "name": "Create Great Artwork"})
        self.assertEqual(
            [s["skill"] for s in rows[0]["skills"]],
            ["MINING", "DANCE"])

    def test_unit_history_upsert_overwrites_goal_and_skills(self):
        # The Store upserts on (unit_id, tick): re-recording a
        # tick overwrites the goal/skills — this is how the
        # 04-12 sample's garbage traits/emotions (recorded before
        # the Lua fix) get replaced by a fresh collect.
        self.store.record_unit_history(
            1200, 42, job="Miner",
            goal={"type": 4, "name": "Create Great Artwork"},
            skills=[])
        self.store.record_unit_history(
            1200, 42, job="Miner",
            goal={"type": 1, "name": "Be a Father"},
            skills=[{"skill": "MINING", "rating": "Adequate",
                     "rating_num": 2, "experience": 0}])
        rows = self.store.unit_history(42)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["goal"]["name"], "Be a Father")
        self.assertEqual(len(rows[0]["skills"]), 1)

    def test_unit_history_limit_returns_most_recent(self):
        # Table 4 row 7: a limit means the MOST RECENT N samples,
        # still oldest-first — not the earliest N.
        for i in range(5):
            self.store.record_unit_history(
                (i + 1) * 1200, 42, pos=[97, 97, 175],
                job=f"Day{i + 1}")
        rows = self.store.unit_history(42, limit=2)
        self.assertEqual([r["job"] for r in rows], ["Day4", "Day5"])
        # No limit: all five, oldest first.
        rows = self.store.unit_history(42)
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[0]["job"], "Day1")

    def test_deaths_round_trip(self):
        self.store.record_death(2400, 42, "died of thirst",
                                history_ref="1200")
        got = self.store.deaths()
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["cause"], "died of thirst")
        self.assertEqual(got[0]["history_ref"], "1200")

    def test_deaths_record_fort(self):
        # Fort attribution (2026-12-04): the loaded save-dir
        # name is recorded with the death; the default is ''
        # (unattributed).
        self.store.record_death(2400, 42, "died of thirst",
                                fort="region5-00245-04-20")
        self.store.record_death(2400, 43, "died of hunger")
        got = {d["unit_id"]: d for d in self.store.deaths()}
        self.assertEqual(got[42]["fort"], "region5-00245-04-20")
        self.assertEqual(got[43]["fort"], "")

    def test_deaths_malformed_fort_stored_empty(self):
        # A non-string fort (a malformed caller) stores as ''
        # — it must not poison the row or raise.
        self.store.record_death(2400, 42, "died of thirst",
                                fort=123)  # type: ignore[arg-type]
        self.assertEqual(self.store.deaths()[0]["fort"], "")

    def test_deaths_rerecord_empty_fort_keeps_fort(self):
        # A re-record with an empty fort (e.g. a daemon start
        # that could not resolve the save dir) never clobbers
        # the attribution a live sweep wrote; a re-record with
        # a fort updates it, like cause/history_ref.
        self.store.record_death(2400, 42, "died of thirst",
                                fort="region5-00245-04-20")
        self.store.record_death(2400, 42, "died of thirst")
        self.assertEqual(self.store.deaths()[0]["fort"],
                         "region5-00245-04-20")
        self.store.record_death(
            2400, 42, "died of thirst",
            fort="region5-00245-04-20-00245-06-05")
        self.assertEqual(self.store.deaths()[0]["fort"],
                         "region5-00245-04-20-00245-06-05")

    def test_deaths_migration_adds_fort_column(self):
        # A DB created before the fort column (raw CREATE
        # without it) gains the column on open, and its old
        # rows read as unattributed ('').
        import sqlite3

        path = Path(self.tmp.name) / "old.db"
        conn = sqlite3.connect(str(path))
        conn.execute(
            "CREATE TABLE deaths (unit_id INTEGER NOT NULL,"
            " tick INTEGER NOT NULL, cause TEXT NOT NULL,"
            " history_ref TEXT NOT NULL DEFAULT '',"
            " PRIMARY KEY (unit_id, tick))")
        conn.execute(
            "INSERT INTO deaths (unit_id, tick, cause) "
            "VALUES (42, 2400, 'died of thirst')")
        conn.commit()
        conn.close()
        old = Store(path)
        try:
            got = old.deaths()
            self.assertEqual(len(got), 1)
            self.assertEqual(got[0]["fort"], "")
            old.record_death(2500, 43, "died of hunger",
                             fort="region2-00125-04-01")
            got = {d["unit_id"]: d for d in old.deaths()}
            self.assertEqual(got[43]["fort"],
                             "region2-00125-04-01")
        finally:
            old.close()


class TestDiagnoseDeath(unittest.TestCase):
    def test_thirst(self):
        cause, ref = diagnose_death(
            42, [{"tick": 1200, "thirst": 25000, "hunger": 1000,
                  "sleepiness": 1000, "wounds": []}])
        self.assertIn("died of thirst", cause)
        self.assertIn("25000", cause)
        self.assertEqual(ref, "1200")

    def test_hunger(self):
        cause, _ = diagnose_death(
            42, [{"tick": 1200, "thirst": 1000, "hunger": 45000,
                  "sleepiness": 1000, "wounds": []}])
        self.assertIn("died of hunger", cause)

    def test_thirst_while_insane_names_insanity_not_supply(self):
        # Stukos Unollorbam (live S2): died melancholy with thirst
        # 73909 and drink 29 in stock — an insanity death, never a
        # supply failure. (74184 was the scratch fort's Stukos,
        # not the live one — see proof/stukos-fixture-discrepancy.)
        cause, ref = diagnose_death(
            42, [{"tick": 1200, "thirst": 73909, "hunger": 1000,
                  "sleepiness": 1000, "wounds": [],
                  "mood": 5, "mood_name": "Melancholy"}])
        self.assertIn("died of thirst while insane", cause)
        self.assertIn("melancholy", cause)
        self.assertIn("73909", cause)
        self.assertIn("would not drink", cause)
        self.assertIn("not a supply failure", cause)
        self.assertIn("slab", cause)
        self.assertNotIn("no drink available", cause)
        self.assertEqual(ref, "1200")

    def test_hunger_while_insane_raving(self):
        cause, _ = diagnose_death(
            42, [{"tick": 1200, "thirst": 1000, "hunger": 45000,
                  "sleepiness": 1000, "wounds": [],
                  "mood": 6, "mood_name": "Raving"}])
        self.assertIn("died of hunger while insane", cause)
        self.assertIn("raving", cause)
        self.assertIn("would not eat", cause)
        self.assertNotIn("no food available", cause)

    def test_insane_by_mood_name_only(self):
        # No mood int (an old row, or an unreadable one) but the
        # name says Berserk — still an insanity death; the name is
        # matched case-insensitively.
        cause, _ = diagnose_death(
            42, [{"tick": 1200, "thirst": 25000, "hunger": 1000,
                  "sleepiness": 1000, "wounds": [],
                  "mood_name": "Berserk"}])
        self.assertIn("while insane (berserk", cause)

    def test_malformed_mood_reads_sane(self):
        # A mood that is not a strict int never invents insanity.
        cause, _ = diagnose_death(
            42, [{"tick": 1200, "thirst": 25000, "hunger": 1000,
                  "sleepiness": 1000, "wounds": [],
                  "mood": "5", "mood_name": "none"}])
        self.assertIn("no drink available", cause)
        self.assertNotIn("insane", cause)

    def test_wounds(self):
        cause, _ = diagnose_death(
            42, [{"tick": 1200, "thirst": 1000, "hunger": 1000,
                  "sleepiness": 1000,
                  "wounds": [{"type": "cut"}, {"type": "bruise"}]}])
        self.assertIn("died of wounds", cause)
        self.assertIn("2 wounds", cause)

    def test_no_history(self):
        cause, ref = diagnose_death(42, [])
        self.assertIn("unknown", cause)
        self.assertEqual(ref, "")

    def test_nothing_at_threshold(self):
        cause, _ = diagnose_death(
            42, [{"tick": 1200, "thirst": 1000, "hunger": 1000,
                  "sleepiness": 1000, "wounds": []}])
        self.assertIn("unknown cause", cause)

    # Death-cause misattribution (2026-12-05, live S2): the old
    # reports fallback scanned the collect's announcements —
    # structured dicts from reports.lua ({"text", "year", "time",
    # ...}) — for any "died"/"dead" line and attached it as the
    # cause. Cog Kêshshakkilrud (unit 14183, no need at
    # threshold, no wounds) died 63 ticks after Bëmbul
    # Libashuzol (unit 10358, 3 wounds) and was recorded as
    # "unknown cause — last report: Bëmbul Libashuzol, Hunter
    # has been found dead." — another dwarf's announcement as
    # Cog's cause. diagnose_death no longer takes reports at
    # all: the cause comes from the unit's own history only,
    # and a unit with no own evidence gets the plain unknown
    # below. (The 2026-12-02 tick-kill the old tests guarded —
    # .lower() on a dict announcement — died with the
    # fallback: there is no reports path left to crash on.)
    def _healthy_history(self):
        return [{"tick": 1200, "thirst": 1000, "hunger": 1000,
                 "sleepiness": 1000, "wounds": []}]

    def test_live_cog_second_death_carries_no_announcement(self):
        # Cog's exact last sample (live S2, tick 135838024):
        # thirst 5910, hunger 6587, sleepiness 45308, no wounds,
        # sane. The corrected text is the plain unknown — never
        # Bëmbul's announcement, never a "last report" line.
        cause, ref = diagnose_death(
            14183, [{"tick": 135838024, "thirst": 5910,
                     "hunger": 6587, "sleepiness": 45308,
                     "wounds": [], "mood": -1,
                     "mood_name": "none"}])
        self.assertEqual(
            cause, "unknown cause — no need at threshold, no "
            "wounds in the last sample")
        self.assertNotIn("Bëmbul", cause)
        self.assertNotIn("last report", cause)
        self.assertEqual(ref, "135838024")

    def test_live_bembul_first_death_keeps_wounds_cause(self):
        # The other half of the live pair: Bëmbul's last sample
        # carries 3 wounds, so his own cause is the wounds
        # diagnosis — the announcement was never needed for it.
        cause, ref = diagnose_death(
            10358, [{"tick": 135838024, "thirst": 17198,
                     "hunger": 36975, "sleepiness": 1000,
                     "wounds": [{"id": 52, "parts": 1},
                                {"id": 53, "parts": 1},
                                {"id": 54, "parts": 1}]}])
        self.assertEqual(
            cause, "died of wounds (3 wounds in the last sample)")
        self.assertEqual(ref, "135838024")

    def test_healthy_history_is_plain_unknown(self):
        # The general case behind the Cog fix: a healthy last
        # sample diagnoses to the plain unknown, exact text.
        cause, _ = diagnose_death(42, self._healthy_history())
        self.assertEqual(
            cause, "unknown cause — no need at threshold, no "
            "wounds in the last sample")


class TestJobAccounting(unittest.TestCase):
    """M7: per-type queued/completed/cancelled/vanished tallies
    with a take that renders a closed window once."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_tallies_reconcile_and_take_consumes_once(self):
        self.store.record_job_queued("BrewDrink", 31)
        self.store.record_job_queued("MakeBarrel", 1)
        for _ in range(5):
            self.store.record_job_outcome("BrewDrink", "completed")
        for _ in range(26):
            self.store.record_job_outcome("BrewDrink", "vanished")
        self.store.record_job_outcome("MakeBarrel", "vanished")
        deltas = self.store.take_job_accounting([], consume=True)
        self.assertEqual(deltas["BrewDrink"],
                         {"queued": 31, "completed": 5,
                          "cancelled": 0, "vanished": 26})
        self.assertEqual(deltas["MakeBarrel"],
                         {"queued": 1, "completed": 0,
                          "cancelled": 0, "vanished": 1})
        for key, d in deltas.items():
            self.assertEqual(
                d["queued"],
                d["completed"] + d["cancelled"] + d["vanished"],
                key)
        # Consumed: the same take is empty now.
        self.assertEqual(self.store.take_job_accounting([]), {})

    def test_record_job_completions_batches_one_transaction(self):
        # The stall fix (2026-12-04 scratch retry): a watcher-log
        # replay of 9,102 completions cost ~18,000 commits through
        # the per-event pair. The batch writes the same tallies in
        # one executemany + one commit.
        self.store.record_job_completions(
            {"Drink2": 5, "Eat": 3, "Sleep": 2})
        self.store.record_job_completions({"Drink2": 2})
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["Drink2"],
                         {"queued": 7, "completed": 7,
                          "cancelled": 0, "vanished": 0})
        self.assertEqual(deltas["Eat"],
                         {"queued": 3, "completed": 3,
                          "cancelled": 0, "vanished": 0})
        self.assertEqual(deltas["Sleep"],
                         {"queued": 2, "completed": 2,
                          "cancelled": 0, "vanished": 0})

    def test_record_job_completions_malformed_degrades(self):
        # Malformed types degrade to "?", non-positive and non-int
        # counts are ignored, an empty or non-mapping batch writes
        # nothing and never raises.
        self.store.record_job_completions(
            {"  ": 2, None: 1, "Eat": 0, "Sleep": -1, "Drink2": 3})
        self.store.record_job_completions({})
        self.store.record_job_completions(None)
        self.store.record_job_completions({"Eat": 1.5})
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["?"],
                         {"queued": 3, "completed": 3,
                          "cancelled": 0, "vanished": 0})
        self.assertEqual(deltas["Drink2"],
                         {"queued": 3, "completed": 3,
                          "cancelled": 0, "vanished": 0})
        self.assertNotIn("Eat", deltas)
        self.assertNotIn("Sleep", deltas)

    def test_live_types_do_not_render(self):
        self.store.record_job_queued("BrewDrink", 3)
        self.store.record_job_outcome("BrewDrink", "vanished")
        # The queue is still live: the window is open.
        self.assertEqual(
            self.store.take_job_accounting(["BrewDrink"]), {})
        # Peek does not consume: the delta is still there once
        # the queue empties.
        self.assertEqual(
            self.store.take_job_accounting(["BrewDrink"],
                                           consume=False), {})
        self.assertEqual(
            self.store.take_job_accounting([], consume=False),
            {"BrewDrink": {"queued": 3, "completed": 0,
                           "cancelled": 0, "vanished": 1}})

    def test_seed_inserts_only_when_new(self):
        self.store.seed_job_accounting("BrewDrink", 10)
        # A restart re-seeds the same live jobs: no double count.
        self.store.seed_job_accounting("BrewDrink", 10)
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["BrewDrink"]["queued"], 10)
        # But a type with a row keeps tallying appearances.
        self.store.record_job_queued("BrewDrink", 2)
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["BrewDrink"]["queued"], 12)

    def test_malformed_types_and_kinds_never_raise(self):
        self.store.record_job_queued(None, 1)
        self.store.record_job_queued("", 1)
        self.store.record_job_queued(123, 1)
        self.store.record_job_queued("BrewDrink", 0)
        self.store.record_job_queued("BrewDrink", -2)
        self.store.record_job_outcome("BrewDrink", "bogus")
        self.store.record_job_outcome(None, "vanished")
        self.store.seed_job_accounting("BrewDrink", 0)
        deltas = self.store.take_job_accounting(None, consume=False)
        self.assertEqual(deltas["?"]["queued"], 2)
        self.assertEqual(deltas["123"]["queued"], 1)
        self.assertEqual(deltas["?"]["vanished"], 1)
        self.assertNotIn("BrewDrink", deltas)
        # A non-iterable live_types degrades to "none live".
        deltas = self.store.take_job_accounting(7, consume=False)
        self.assertIn("?", deltas)

class TestStoreJobAccountingReset(unittest.TestCase):
    """M7 residuals: the live-job seed read + the fort-change
    wipe (job_accounting tallies + job_first_seen ages)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_known_live_job_ids_round_trip(self):
        self.store.job_ages(1000, [7, 8, 9])
        self.assertEqual(self.store.known_live_job_ids(), {7, 8, 9})
        self.store.job_ages(2000, [8])
        self.assertEqual(self.store.known_live_job_ids(), {8})

    def test_known_live_job_ids_empty_on_fresh_store(self):
        self.assertEqual(self.store.known_live_job_ids(), set())

    def test_reset_job_accounting_wipes_both_tables(self):
        self.store.job_ages(1000, [7, 8])
        self.store.record_job_queued("FellTree", 2)
        self.store.record_job_outcome("FellTree", "completed")
        self.store.reset_job_accounting()
        self.assertEqual(self.store.known_live_job_ids(), set())
        self.assertEqual(
            self.store.take_job_accounting([], consume=False), {})
        rows = self.store.conn.execute(
            "SELECT COUNT(*) FROM job_accounting").fetchone()
        self.assertEqual(rows[0], 0)
        # The wipe is a clean slate, not a broken Store: the
        # new fort's baseline re-seeds from its first sample.
        self.store.job_ages(3000, [600])
        self.assertEqual(self.store.known_live_job_ids(), {600})
        self.store.seed_job_accounting("FellTree", 1)
        self.assertEqual(
            self.store.take_job_accounting(["FellTree"],
                                           consume=False), {})


class TestStoreBuildingHistory(unittest.TestCase):
    # R3-P1-1: one identity per building id — subtype, centre,
    # first-seen and last-seen tick. Fixture values use the
    # live buildings.lua shape: {id, type, subtype,
    # center: [x, y, z]}.
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _carpenters(self, bid=7, center=(93, 105, 175)):
        return {"id": bid, "type": "Workshop",
                "subtype": "Carpenters", "center": list(center)}

    def test_first_seen_kept_last_seen_moves(self):
        self.store.record_buildings(1200, [self._carpenters()])
        self.store.record_buildings(2400, [self._carpenters()])
        rows = self.store.buildings_in_range(0, 10000)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], 7)
        self.assertEqual(rows[0]["subtype"], "Carpenters")
        self.assertEqual(rows[0]["center"], [93, 105, 175])
        self.assertEqual(rows[0]["first_seen_tick"], 1200)
        self.assertEqual(rows[0]["last_seen_tick"], 2400)

    def test_building_first_seen_one_day_in_history_the_next(self):
        # A Carpenters first seen on day 1, still live on day 2,
        # is in day 2's history with its day-1 first-seen tick.
        self.store.record_buildings(1200, [self._carpenters()])
        self.store.record_buildings(2400, [self._carpenters()])
        rows = self.store.buildings_in_range(2400, 3599)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["first_seen_tick"], 1200)

    def test_demolished_building_stays_in_history(self):
        self.store.record_buildings(1200, [self._carpenters()])
        # Day 2's sample has no Carpenters: it was demolished.
        # The row stays, with its first-seen date — a range
        # covering day 1 still names it; a range after its last
        # sighting does not.
        rows = self.store.buildings_in_range(0, 2399)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["first_seen_tick"], 1200)
        self.assertEqual(rows[0]["last_seen_tick"], 1200)
        self.assertEqual(self.store.buildings_in_range(2400, 3599),
                         [])

    def test_malformed_buildings_fail_open(self):
        self.assertEqual(self.store.record_buildings(1200, None), 0)
        self.assertEqual(self.store.record_buildings(1200, "nope"),
                         0)
        self.assertEqual(self.store.record_buildings("1200", [
            self._carpenters()]), 0)
        self.assertEqual(self.store.record_buildings(
            1200, [
                "not a dict",
                {"type": "Workshop", "subtype": "Still"},  # no id
                {"id": True, "type": "Workshop",
                 "subtype": "Still"},  # bool id
                {"id": "7", "type": "Workshop",
                 "subtype": "Still"},  # str id
            ]), 0)
        # A bad centre does not drop the building — it records
        # with an empty centre; the map reader skips it.
        self.assertEqual(self.store.record_buildings(
            1200, [
                {"id": 8, "type": "Workshop", "subtype": "Still",
                 "center": [1, 2]},  # short centre
                {"id": 9, "type": "Workshop", "subtype": "Still",
                 "center": [1, 2, "z"]},  # non-int centre
                {"id": 10, "type": "Workshop", "subtype": "Still",
                 "center": [1, 2, True]},  # bool centre
                {"id": 11, "type": "Workshop",
                 "subtype": "Still", "center": "nowhere"},
            ]), 4)
        rows = self.store.buildings_in_range(0, 10000)
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(r["center"] == [] for r in rows))
        self.assertEqual(self.store.buildings_in_range("a", 10000),
                         [])
        self.assertEqual(self.store.buildings_in_range(0, None), [])

    def test_same_id_new_subtype_restarts_first_seen(self):
        self.store.record_buildings(1200, [self._carpenters()])
        # The id is reused for a different building: a new
        # incarnation, not a merge of two buildings.
        self.store.record_buildings(2400, [
            {"id": 7, "type": "Workshop", "subtype": "Still",
             "center": [95, 108, 175]}])
        rows = self.store.buildings_in_range(0, 10000)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["subtype"], "Still")
        self.assertEqual(rows[0]["first_seen_tick"], 2400)

    def test_clear_timeline_wipes_building_history(self):
        self.store.record_buildings(1200, [self._carpenters()])
        self.store.clear_timeline()
        self.assertEqual(self.store.buildings_in_range(0, 10000), [])


if __name__ == "__main__":
    unittest.main()
