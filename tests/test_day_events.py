"""Tests for the day's-events reader (day_events.py).

The diary audit of 2026-11-27 found the feed had never seen the
day's events: the Journal holds only daemon lifecycle kinds, while
the real stream (job completions, reports, arrivals, cancellations)
sits in the daemon's bus event log. The reader classifies and
noise-filters that log. These tests run against synthetic JSONL so
they never touch the live game.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.clock import absolute_tick  # noqa: E402
from dfagent_harness.day_events import (  # noqa: E402
    _ANNOUNCEMENT_KIND_BY_TYPE, read_day_events, report_kind)

DAY = 100800  # 125-04-01


def _event(etype, tick, year=125, **data):
    return {"type": etype, "tick": tick, "year": year,
            "at": 1795700000, "source": "poll", "data": data}


def _write(events):
    tmp = tempfile.NamedTemporaryFile("w", suffix=".jsonl",
                                      delete=False)
    for e in events:
        tmp.write(json.dumps(e) + "\n")
    tmp.close()
    return Path(tmp.name)


class TestReadDayEvents(unittest.TestCase):
    def test_missing_file_is_empty_not_an_error(self):
        out = read_day_events(Path("/tmp/does-not-exist-urist.jsonl"),
                              125, DAY)
        self.assertFalse(out["has_events"])
        self.assertEqual(out["reports"], [])
        self.assertEqual(out["known_names"], {})

    def test_none_path_is_empty(self):
        out = read_day_events(None, 125, DAY)
        self.assertFalse(out["has_events"])

    def test_malformed_lines_are_skipped(self):
        path = Path(tempfile.mktemp(suffix=".jsonl"))
        path.write_text(
            "not json\n"
            "{\"type\": \"report\", \"tick\": 100900, \"year\": 125,"
            " \"data\": {\"text\": \"A caravan from Umshadònul has"
            " arrived.\"}}\n"
            "[1, 2, 3]\n"
            "{\"type\": \"report\", \"tick\": \"soon\", \"year\": 125,"
            " \"data\": {\"text\": \"x\"}}\n")
        out = read_day_events(path, 125, DAY)
        self.assertEqual(
            out["reports"],
            ["A caravan from Umshadònul has arrived."])

    def test_reports_keep_fort_news_drop_combat_and_fragments(self):
        path = _write([
            _event("report", 100900, text=(
                "A caravan from Umshadònul has arrived.")),
            _event("report", 100901, text=(
                "The merchants need a trade depot to unload their"
                " goods.")),
            _event("report", 100902, text=(
                "The outpost liaison Dîshmab Cattentad from"
                " Umshadònul has arrived.")),
            _event("report", 100903, text="Some migrants have"
                                          " arrived."),
            _event("report", 100904, text=(
                "Mestthos Zassezuk has become a Herbalist.")),
            _event("report", 100905, text=(
                "The dwarves were unable to complete the"
                " Carpenter's Workshop.")),
            _event("report", 100906, text=(
                "The stray dog misses the hoary marmot!")),
            _event("report", 100907, text=(
                "The hoary marmot scratches the stray dog in the"
                " throat, tearing the skin!")),
            _event("report", 100908, text="ashen item."),
            _event("report", 100909, text="It has started raining."),
            _event("report", 100910, text=(
                "A caravan from Umshadònul has arrived.")),
        ])
        out = read_day_events(path, 125, DAY)
        self.assertEqual(out["reports"], [
            "A caravan from Umshadònul has arrived.",
            "The merchants need a trade depot to unload their"
            " goods.",
            "The outpost liaison Dîshmab Cattentad from"
            " Umshadònul has arrived.",
            "Some migrants have arrived.",
            "Mestthos Zassezuk has become a Herbalist.",
            "The dwarves were unable to complete the"
            " Carpenter's Workshop.",
        ])
        self.assertEqual(out["weather"], ["It has started raining."])
        self.assertEqual(out["dropped_reports"], 3)
        self.assertTrue(out["has_events"])

    def test_world_announcement_popup_text_reaches_the_feed(self):
        # LP-17: the Metfevries conquest popup is captured into the
        # bus as a report event (announcement_popup.resolve_popup).
        # The feed must KEEP it — before the "conquered" substring
        # it was dropped as unrecognised noise (dropped_reports),
        # so the diary would never have seen the conquest.
        path = _write([
            _event("report", 100900, text=(
                "The hamlet of Metfevries, a half day's travel to"
                " the northeast, has been conquered and now looks"
                " to your thriving economy for its future"
                " prosperity. Press Enter to close window.")),
        ])
        out = read_day_events(path, 125, DAY)
        self.assertEqual(len(out["reports"]), 1)
        self.assertIn("Metfevries", out["reports"][0])
        self.assertIn("has been conquered", out["reports"][0])
        self.assertEqual(out["dropped_reports"], 0)

    def test_year_filter_ignores_the_other_fort(self):
        path = _write([
            _event("report", 100900, year=306, text=(
                "A caravan from Umshadònul has arrived.")),
            _event("report", 100901, text=(
                "A caravan from Umshadònul has arrived.")),
        ])
        out = read_day_events(path, 125, DAY)
        self.assertEqual(len(out["reports"]), 1)

    def test_completions_group_by_worker_and_job(self):
        path = _write([
            _event("job_completed", 100900, job_type="Drink2",
                   worker_id=5409),
            _event("job_completed", 100901, job_type="Drink2",
                   worker_id=5409),
            _event("job_completed", 100902, job_type="Drink2",
                   worker_id=5410),
            _event("job_completed", 100903,
                   job_type="ConstructBuilding", worker_id=5410),
            _event("job_completed", 100904,
                   job_type="ConstructBuilding", worker_id=5410),
            _event("job_completed", 100905, job_type="GatherPlants",
                   worker_id=None),
            _event("job_completed", 100906, job_type="GatherPlants",
                   worker_id=None),
        ])
        names = {5409: "Olon Medtobalod", 5410: "Lòr Mebzuthkin"}
        out = read_day_events(path, 125, DAY, names)
        by_key = {(c["name"], c["job"]): c
                  for c in out["completions"]}
        self.assertEqual(by_key[("Olon Medtobalod", "Drink2")][
            "count"], 2)
        self.assertTrue(by_key[("Olon Medtobalod", "Drink2")][
            "routine"])
        self.assertEqual(by_key[("Lòr Mebzuthkin",
                                 "ConstructBuilding")]["count"], 2)
        self.assertFalse(by_key[("Lòr Mebzuthkin",
                                 "ConstructBuilding")]["routine"])
        self.assertEqual(by_key[("", "GatherPlants")]["count"], 2)
        self.assertEqual(by_key[("Olon Medtobalod", "Drink2")][
            "worker_id"], 5409)

    def test_cancellations_name_dwarf_and_job_but_not_reason(self):
        # The report text is truncated ("Needs " cut off) — the
        # feed states the cancellation and never the reason.
        path = _write([
            _event("job_cancelled", 100900, text=(
                "Lòr Mebzuthkin, expedition leader cancels"
                " Construct Building: Needs ")),
        ])
        out = read_day_events(path, 125, DAY)
        self.assertEqual(out["cancellations"], [
            {"name": "Lòr Mebzuthkin",
             "job": "Construct Building"}])

    def test_arrivals_name_migrants_and_fill_known_names(self):
        path = _write([
            _event("citizen_new", 201600, unit_id=1700,
                   name="Litast Aknònul", profession="Bowyer",
                   pos=[20, 1, 181]),
            _event("citizen_new", 201600, unit_id=1778,
                   name="Cog Letmossazir", profession="Stonecrafter",
                   pos=[33, 7, 180]),
        ])
        out = read_day_events(path, 125, 201600)
        self.assertEqual(out["arrivals"], [
            {"name": "Litast Aknònul", "profession": "Bowyer"},
            {"name": "Cog Letmossazir",
             "profession": "Stonecrafter"},
        ])
        self.assertEqual(out["known_names"][1700]["name"],
                         "Litast Aknònul")
        self.assertEqual(out["known_names"][1778]["profession"],
                         "Stonecrafter")

    def test_citizen_gone_reload_artifact_is_dropped(self):
        # 04-01: the migrants "gone" at the day's first tick, then
        # citizen_new at 201600 — the poller re-baselining after a
        # reload, not a departure.
        path = _write([
            _event("citizen_gone", 100800, unit_id=1778,
                   name="Cog Letmossazir", pos=[33, 7, 180]),
            _event("citizen_new", 201600, unit_id=1778,
                   name="Cog Letmossazir", profession="Stonecrafter",
                   pos=[33, 7, 180]),
            _event("citizen_gone", 100900, unit_id=9999,
                   name="Gone For Good", pos=[1, 1, 175]),
        ])
        out = read_day_events(path, 125, DAY)
        self.assertEqual(out["departures"],
                         [{"name": "Gone For Good"}])

    def test_deaths_name_citizens_and_count_wildlife(self):
        path = _write([
            _event("unit_death", 100900, unit_id=5409),
            _event("unit_death", 100901, unit_id=5555),
        ])
        out = read_day_events(path, 125, DAY,
                              {5409: "Olon Medtobalod"})
        self.assertEqual(out["deaths"],
                         [{"name": "Olon Medtobalod"}])
        self.assertEqual(out["wildlife_deaths"], 1)

    def test_stock_low_alerts_are_dated(self):
        # The 06-20 "ran out today" dispute: drink hit 0 at tick
        # 192076, which is 06-21's day, not 06-20's.
        path = _write([
            _event("stock_low", 171344, kind="drink", units=9,
                   threshold=20),
            _event("stock_low", 192076, kind="drink", units=0,
                   threshold=20),
        ])
        out = read_day_events(path, 125, 170400)
        self.assertEqual(out["stock_alerts"],
                         [{"kind": "drink", "units": 9}])
        out2 = read_day_events(path, 125, 192000)
        self.assertEqual(out2["stock_alerts"],
                         [{"kind": "drink", "units": 0}])

    def test_events_outside_the_day_are_excluded(self):
        path = _write([
            _event("report", 100799, text=(
                "A caravan from Umshadònul has arrived.")),
            _event("report", 102000, text=(
                "A caravan from Umshadònul has arrived.")),
        ])
        out = read_day_events(path, 125, DAY)
        self.assertEqual(out["reports"], [])
        self.assertFalse(out["has_events"])

    def test_distress_events_are_named(self):
        path = _write([
            _event("dwarf_distress", 100900, unit_id=5408,
                   name="Rakust Cattenaval", kind="wounded",
                   detail="1 wound(s)"),
        ])
        out = read_day_events(path, 125, DAY)
        self.assertEqual(out["distress"], [
            {"name": "Rakust Cattenaval", "kind": "wounded"}])


def _raw(kind, tick, year=125, **fields):
    row = {"kind": kind, "tick": tick, "year": year}
    row.update(fields)
    return row


def _write_raw(rows):
    tmp = tempfile.NamedTemporaryFile("w", suffix=".jsonl",
                                      delete=False)
    for r in rows:
        tmp.write(json.dumps(r) + "\n")
    tmp.close()
    return Path(tmp.name)


class TestReadDayEventsWatchLog(unittest.TestCase):
    def test_raw_custom_reaction_is_read_with_pos_and_worker(self):
        # The bus has no CustomReaction in year 125; the raw log
        # is the only source for workshop jobs.
        bus = _write([])
        raw = _write_raw([
            _raw("JOB_COMPLETED", 100900, job_id=95,
                 job_type="CustomReaction", worker_id=5412,
                 pos=[95, 108, 175]),
        ])
        out = read_day_events(bus, 125, DAY, names={5412: "Mestthos"},
                              watch_log_path=raw)
        self.assertEqual(out["completions"], [{
            "name": "Mestthos", "job": "CustomReaction", "count": 1,
            "routine": False, "workers": ["Mestthos"],
            "worker_id": 5412, "pos": [95, 108, 175],
            "job_id": 95}])

    def test_raw_re_reports_collapse_to_one(self):
        # One completion re-reported 15 times at nearby ticks is
        # one completion, not fifteen.
        bus = _write([])
        raw = _write_raw([
            _raw("JOB_COMPLETED", 100900 + i, job_id=78,
                 job_type="ConstructBuilding", worker_id=5410,
                 pos=[93, 105, 175])
            for i in range(15)
        ])
        out = read_day_events(bus, 125, DAY, names={5410: "Lòr"},
                              watch_log_path=raw)
        self.assertEqual(len(out["completions"]), 1)
        self.assertEqual(out["completions"][0]["count"], 1)

    def test_same_job_id_reused_670_ticks_apart_is_two(self):
        # Job ids are reused: the same (job_id, type, pos, worker)
        # 670 ticks apart is two different completions (the 300
        # queued window), not one re-report.
        bus = _write([])
        raw = _write_raw([
            _raw("JOB_COMPLETED", 100900, job_id=90,
                 job_type="CustomReaction", worker_id=5410,
                 pos=[93, 105, 175]),
            _raw("JOB_COMPLETED", 101570, job_id=90,
                 job_type="CustomReaction", worker_id=5410,
                 pos=[93, 105, 175]),
        ])
        out = read_day_events(bus, 125, DAY, names={5410: "Lòr"},
                              watch_log_path=raw)
        self.assertEqual(len(out["completions"]), 1)
        self.assertEqual(out["completions"][0]["count"], 2)

    def test_one_drink_spanning_two_job_ids_is_one(self):
        # The defect the first dedup rule missed: one drink spans
        # several job ids (a Drink2 cancelled and re-queued when
        # the dwarf is interrupted, the watcher logging a
        # completion when a job disappears). Olon's 04-01 drink
        # is jobs 85 (first 101599) and 86 (first 101863): two
        # job ids, one drink — the drink stock fell by one, not
        # two. The key is (worker, job, position), no job id.
        bus = _write([])
        raw = _write_raw([
            _raw("JOB_COMPLETED", 101599, job_id=85,
                 job_type="Drink2", worker_id=5409,
                 pos=[97, 95, 175]),
            _raw("JOB_COMPLETED", 101830, job_id=85,
                 job_type="Drink2", worker_id=5409,
                 pos=[97, 95, 175]),
            _raw("JOB_COMPLETED", 101863, job_id=86,
                 job_type="Drink2", worker_id=5409,
                 pos=[97, 95, 175]),
            _raw("JOB_COMPLETED", 101919, job_id=86,
                 job_type="Drink2", worker_id=5409,
                 pos=[97, 95, 175]),
        ])
        out = read_day_events(bus, 125, DAY, names={5409: "Olon"},
                              watch_log_path=raw)
        self.assertEqual(
            [(c["job"], c["count"]) for c in out["completions"]],
            [("Drink2", 1)])

    def test_two_need_job_drinks_far_apart_are_two(self):
        # The 5000-tick need-job window is long, not infinite:
        # two drinks more than 5000 ticks apart are two drinks.
        bus = _write([])
        raw = _write_raw([
            _raw("JOB_COMPLETED", 100900, job_id=85,
                 job_type="Drink2", worker_id=5409,
                 pos=[97, 95, 175]),
            _raw("JOB_COMPLETED", 106000, job_id=86,
                 job_type="Drink2", worker_id=5409,
                 pos=[97, 95, 175]),
        ])
        out = read_day_events(bus, 125, DAY, names={5409: "Olon"},
                              watch_log_path=raw)
        self.assertEqual(
            [(c["job"], c["count"]) for c in out["completions"]],
            [("Drink2", 1)])
        out2 = read_day_events(bus, 125, 105600,
                               names={5409: "Olon"},
                               watch_log_path=raw)
        self.assertEqual(
            [(c["job"], c["count"]) for c in out2["completions"]],
            [("Drink2", 1)])

    def test_bus_row_duplicating_raw_by_worker_and_tick_is_dropped(self):
        # The bus dedup is (worker, job, tick-window), not
        # (job_id, job): a bus row for the same drink under a
        # different job id is still the same drink.
        bus = _write([
            _event("job_completed", 100900, job_type="Drink2",
                   worker_id=5409, job_id=999),
        ])
        raw = _write_raw([
            _raw("JOB_COMPLETED", 100900, job_id=85,
                 job_type="Drink2", worker_id=5409,
                 pos=[97, 95, 175]),
        ])
        out = read_day_events(bus, 125, DAY, names={5409: "Olon"},
                              watch_log_path=raw)
        self.assertEqual(
            [(c["job"], c["count"]) for c in out["completions"]],
            [("Drink2", 1)])

    def test_bus_row_same_job_different_worker_is_kept(self):
        # Two dwarves drinking are two drinks, even at the same
        # tick and the same stockpile.
        bus = _write([
            _event("job_completed", 100900, job_type="Drink2",
                   worker_id=5411, job_id=86),
        ])
        raw = _write_raw([
            _raw("JOB_COMPLETED", 100900, job_id=85,
                 job_type="Drink2", worker_id=5409,
                 pos=[97, 95, 175]),
        ])
        out = read_day_events(
            bus, 125, DAY, names={5409: "Olon", 5411: "Zulban"},
            watch_log_path=raw)
        self.assertEqual(
            sorted((c["name"], c["count"])
                   for c in out["completions"]),
            [("Olon", 1), ("Zulban", 1)])

    def test_bus_row_same_job_far_outside_cluster_is_kept(self):
        # A bus row for the same worker and job, but thousands of
        # ticks after the raw cluster ended, is a second drink,
        # not a duplicate.
        bus = _write([
            _event("job_completed", 106500, job_type="Drink2",
                   worker_id=5409, job_id=86),
        ])
        raw = _write_raw([
            _raw("JOB_COMPLETED", 100900, job_id=85,
                 job_type="Drink2", worker_id=5409,
                 pos=[97, 95, 175]),
        ])
        out = read_day_events(bus, 125, 105600,
                              names={5409: "Olon"},
                              watch_log_path=raw)
        self.assertEqual(
            [(c["job"], c["count"]) for c in out["completions"]],
            [("Drink2", 1)])

    def test_bus_baseline_burst_is_dropped(self):
        # The poller's day-start baseline: every job in progress
        # at the day's first tick, worker None. Three or more
        # worker-None rows at one tick are a baseline, not
        # completions — the 04-01 bus file has 18 of them.
        bus = _write([
            _event("job_completed", 100800, job_type="GatherPlants",
                   worker_id=None, job_id=194),
            _event("job_completed", 100800, job_type="GatherPlants",
                   worker_id=None, job_id=195),
            _event("job_completed", 100800, job_type="Sleep",
                   worker_id=None, job_id=201),
            _event("job_completed", 100900, job_type="Drink2",
                   worker_id=5408, job_id=80),
        ])
        out = read_day_events(bus, 125, DAY,
                              names={5408: "Rakust"})
        self.assertEqual(
            [(c["job"], c["count"]) for c in out["completions"]],
            [("Drink2", 1)])

    def test_bus_row_duplicating_raw_is_dropped_raw_wins(self):
        # The same completion in both logs (same job_id + type)
        # is one completion; the raw row wins for its position.
        bus = _write([
            _event("job_completed", 100900, job_type="ConstructBuilding",
                   worker_id=5410, job_id=78),
        ])
        raw = _write_raw([
            _raw("JOB_COMPLETED", 100900, job_id=78,
                 job_type="ConstructBuilding", worker_id=5410,
                 pos=[93, 105, 175]),
        ])
        out = read_day_events(bus, 125, DAY, names={5410: "Lòr"},
                              watch_log_path=raw)
        self.assertEqual(len(out["completions"]), 1)
        self.assertEqual(out["completions"][0]["pos"], [93, 105, 175])

    def test_bus_completion_pos_is_carried_through(self):
        # Live 2026-12-08 (store-building-history scratch): the
        # bus job_completed for the new carpenter's workshop
        # carried pos [96, 109, 175] (its centre), but the bus
        # path hardcoded pos None in the merge, so the diary's
        # workshop map could never join a bus-only completion
        # to the workshop and it read "constructing a building"
        # instead of "the carpenter's workshop".
        bus = _write([
            _event("job_completed", 102399,
                   job_type="ConstructBuilding", worker_id=5410,
                   job_id=87, pos=[96, 109, 175]),
        ])
        out = read_day_events(bus, 125, 102000,
                              names={5410: "Lòr"})
        self.assertEqual(len(out["completions"]), 1)
        self.assertEqual(out["completions"][0]["pos"],
                         [96, 109, 175])

    def test_bus_completion_malformed_pos_is_dropped(self):
        # Untrusted bus JSON: a malformed pos records no
        # position, never crashes the feed.
        for bad in ("96,109,175", [96, 109], [96, 109, "175"],
                    [96, 109, True], 42):
            bus = _write([
                _event("job_completed", 102399,
                       job_type="ConstructBuilding",
                       worker_id=5410, job_id=87, pos=bad),
            ])
            out = read_day_events(bus, 125, 102000,
                                  names={5410: "Lòr"})
            self.assertEqual(len(out["completions"]), 1, bad)
            self.assertNotIn("pos", out["completions"][0], bad)

    def test_bus_completion_group_pos_dropped_when_spread(self):
        # The group position is carried only when every
        # completion in the group happened at one place.
        bus = _write([
            _event("job_completed", 102399,
                   job_type="ConstructBuilding", worker_id=5410,
                   job_id=87, pos=[96, 109, 175]),
            _event("job_completed", 102500,
                   job_type="ConstructBuilding", worker_id=5410,
                   job_id=88, pos=[93, 105, 175]),
        ])
        out = read_day_events(bus, 125, 102000,
                              names={5410: "Lòr"})
        self.assertEqual(len(out["completions"]), 1)
        self.assertEqual(out["completions"][0]["count"], 2)
        self.assertNotIn("pos", out["completions"][0])

    def test_raw_report_missed_by_bus_is_added_once(self):
        # A report the watcher saw and the drainer did not (the
        # caravan re-observed at 104910, index 5) is dated by its
        # earliest observation (101250, 04-01), not the replay.
        bus = _write([])
        raw = _write_raw([
            _raw("REPORT", 101250, index=5,
                 text="A caravan from Umshadònul has arrived."),
            _raw("REPORT", 104910, index=5,
                 text="A caravan from Umshadònul has arrived."),
        ])
        out = read_day_events(bus, 125, DAY, watch_log_path=raw)
        self.assertEqual(
            out["reports"],
            ["A caravan from Umshadònul has arrived."])
        out2 = read_day_events(
            bus, 125, 104400, watch_log_path=raw)
        self.assertEqual(out2["reports"], [])

    def test_known_names_carry_first_seen_tick(self):
        bus = _write([
            _event("citizen_new", 201600, unit_id=1778,
                   name="Cog Letmossazir", profession="Stonecrafter"),
        ])
        out = read_day_events(bus, 125, 201600)
        self.assertEqual(out["known_names"][1778], {
            "name": "Cog Letmossazir", "profession": "Stonecrafter",
            "first_seen_tick": 201600})

    def test_missing_watch_log_is_bus_only_not_an_error(self):
        bus = _write([
            _event("job_completed", 100900, job_type="Drink2",
                   worker_id=5408, job_id=80),
        ])
        out = read_day_events(
            bus, 125, DAY, names={5408: "Rakust"},
            watch_log_path=Path("/tmp/does-not-exist-urist.jsonl"))
        self.assertEqual(
            [(c["job"], c["count"]) for c in out["completions"]],
            [("Drink2", 1)])

    def test_non_string_raw_report_text_is_skipped_not_a_crash(self):
        # Same class as the bus-path hardening: a watch-log
        # REPORT whose text is not a string must be skipped, not
        # crash the feed — the old `(e.get("text") or
        # "").strip()` raised AttributeError on a truthy
        # non-string.
        bus = _write([])
        raw = _write_raw([
            _raw("REPORT", 100900, index=1, text=12345),
            _raw("REPORT", 100901, index=2,
                 text=["not", "a", "string"]),
            _raw("REPORT", 100902, index=3,
                 text="A caravan has arrived."),
        ])
        out = read_day_events(bus, 125, DAY, watch_log_path=raw)
        self.assertEqual(out["reports"], ["A caravan has arrived."])


class TestCoverage(unittest.TestCase):
    def test_coverage_bus_live_and_watch_dead(self):
        # The bus runs past the day; the watch log ended before
        # it (the real 06-12 shape: bus to 07-08, watch to 06-14).
        # Each source is measured, never assumed.
        bus = _write([
            _event("report", 100900,
                   text="A caravan from Umshadònul has arrived."),
            _event("job_completed", 101000, job_type="Drink2",
                   worker_id=5408, job_id=80),
            _event("report", 100950, year=124,
                   text="Last year's news, not this year's."),
        ])
        watch = _write([
            {"kind": "JOB_COMPLETED", "job_type": "Eat",
             "worker_id": 5407, "pos": [97, 95, 175], "tick": 90000,
             "year": 125, "job_id": 155},
            {"kind": "JOB_COMPLETED", "job_type": "Eat",
             "worker_id": 5407, "pos": [97, 95, 175], "tick": 95000,
             "year": 125, "job_id": 156},
        ])
        out = read_day_events(bus, 125, DAY,
                              watch_log_path=watch)
        cov = out["coverage"]
        self.assertEqual(cov["bus"], {
            "present": True, "first_tick": 100900,
            "last_tick": 101000, "in_day": 2})
        self.assertEqual(cov["watch"], {
            "present": True, "first_tick": 90000,
            "last_tick": 95000, "in_day": 0})

    def test_coverage_missing_files_are_absent_not_an_error(self):
        out = read_day_events(
            Path("/tmp/does-not-exist-urist.jsonl"), 125, DAY,
            watch_log_path=Path("/tmp/does-not-exist-urist.jsonl"))
        cov = out["coverage"]
        self.assertEqual(cov["bus"], {
            "present": False, "first_tick": None,
            "last_tick": None, "in_day": 0})
        self.assertEqual(cov["watch"], {
            "present": False, "first_tick": None,
            "last_tick": None, "in_day": 0})

    def test_completion_name_gated_on_first_seen_tick(self):
        # The real 06-12 case: uid 1700 ate that day, but the name
        # "Litast Aknûnònul" was first recorded at tick 201600,
        # sixteen days later. The feed must not name the dwarf for
        # an event before the record knew the name.
        bus = _write([
            _event("citizen_new", 201600, unit_id=1700,
                   name="Litast Aknûnònul", profession="Bowyer"),
            _event("job_completed", 181929, job_type="Eat",
                   worker_id=1700, job_id=155),
            _event("job_completed", 201700, job_type="Eat",
                   worker_id=1700, job_id=156),
        ])
        early = read_day_events(bus, 125, 181200)
        self.assertEqual(
            [(c["name"], c.get("workers") or []) for c in
             early["completions"]],
            [("", [])])
        late = read_day_events(bus, 125, 201600)
        self.assertEqual(
            [(c["name"], c.get("workers") or []) for c in
             late["completions"]],
            [("Litast Aknûnònul", ["Litast Aknûnònul"])])

    def test_tick_range_malformed_lines_are_skipped(self):
        from dfagent_harness.day_events import _tick_range
        path = Path(tempfile.mktemp(suffix=".jsonl"))
        path.write_text(
            "not json\n"
            "{\"tick\": 100900, \"year\": 125}\n"
            "{\"tick\": \"soon\", \"year\": 125}\n"
            "{\"year\": 125}\n"
            "{\"tick\": 100950, \"year\": 124}\n"
            "[1, 2, 3]\n"
            "{\"tick\": 101000, \"year\": 125}\n")
        self.assertEqual(_tick_range(path, 125, DAY),
                         (100900, 101000, 2))
        self.assertEqual(
            _tick_range(Path("/tmp/does-not-exist-urist.jsonl"),
                        125, DAY),
            (None, None, 0))


class TestReadWorkshopMap(unittest.TestCase):
    def _logs_dir(self, lines_by_file):
        tmp = tempfile.mkdtemp()
        for name, lines in lines_by_file.items():
            Path(tmp, name).write_text("\n".join(
                json.dumps(l) for l in lines) + "\n")
        return Path(tmp)

    def test_build_workshop_reason_maps_pos_to_id_and_kind(self):
        logs = self._logs_dir({
            "m1-20261127-073557.jsonl": [
                {"kind": "action", "action": {
                    "name": "build_workshop", "ok": True,
                    "reason": "still workshop #8 built at "
                              "[95, 108, 175] (construction_stage 3)"}},
                {"kind": "action", "action": {
                    "name": "build_workshop", "ok": True,
                    "reason": "carpenter workshop #7 built at "
                              "[93, 105, 175] (construction_stage 3)"}},
            ],
        })
        from dfagent_harness.day_events import read_workshop_map
        out = read_workshop_map(logs)
        self.assertEqual(out, {
            (95, 108, 175): {"id": 8, "kind": "still"},
            (93, 105, 175): {"id": 7, "kind": "carpenter"},
        })

    def test_failed_builds_malformed_lines_and_other_files_ignored(self):
        logs = self._logs_dir({
            "m1-20261127-073557.jsonl": [
                {"kind": "action", "action": {
                    "name": "build_workshop", "ok": False,
                    "reason": "still workshop #8 built at "
                              "[95, 108, 175] (construction_stage 3)"}},
                {"kind": "action", "action": {
                    "name": "queue_job", "ok": True,
                    "reason": "queue make_bed x1 on building #7"}},
                "not json",
                [1, 2, 3],
                {"kind": "action", "action": {
                    "name": "build_workshop", "ok": True,
                    "reason": "no position here"}},
            ],
            "other.jsonl": [
                {"kind": "action", "action": {
                    "name": "build_workshop", "ok": True,
                    "reason": "still workshop #99 built at "
                              "[1, 2, 3] (construction_stage 3)"}},
            ],
        })
        from dfagent_harness.day_events import read_workshop_map
        self.assertEqual(read_workshop_map(logs), {})

    def test_missing_dir_is_empty_not_an_error(self):
        from dfagent_harness.day_events import read_workshop_map
        self.assertEqual(
            read_workshop_map(Path("/tmp/does-not-exist-urist")),
            {})
        self.assertEqual(read_workshop_map(None), {})


class TestWorkshopMapFromStore(unittest.TestCase):
    # R3-P1-1: the workshop map from the Store's building
    # history — the diary's first source, day-bounded.
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        from dfagent_harness.store import Store
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _buildings(self):
        return [
            {"id": 7, "type": "Workshop", "subtype": "Carpenters",
             "center": [93, 105, 175]},
            {"id": 8, "type": "Workshop", "subtype": "Still",
             "center": [95, 108, 175]},
            {"id": 9, "type": "Furnace", "subtype": "WoodFurnace",
             "center": [90, 100, 175]},
            {"id": 10, "type": "Workshop", "subtype": "Kitchen",
             "center": [97, 110, 175]},
        ]

    def test_store_workshops_map_by_center_with_subtype_kind(self):
        from dfagent_harness.day_events import (
            workshop_map_from_store)
        self.store.record_buildings(1200, self._buildings())
        self.store.record_buildings(2400, self._buildings())
        out = workshop_map_from_store(self.store, 1200, 3599)
        # Workshops only, keyed by centre, kind is the subtype.
        self.assertEqual(out, {
            (93, 105, 175): {"id": 7, "kind": "Carpenters"},
            (95, 108, 175): {"id": 8, "kind": "Still"},
            (97, 110, 175): {"id": 10, "kind": "Kitchen"},
        })

    def test_day_bounded(self):
        from dfagent_harness.day_events import (
            workshop_map_from_store)
        # Carpenters alive days 1-2; Still first seen day 3.
        # Day 1 is ticks 0-1199, day 2 2400-3599, day 3 3600-4799.
        self.store.record_buildings(100, [self._buildings()[0]])
        self.store.record_buildings(2400, [self._buildings()[0]])
        self.store.record_buildings(3600, [self._buildings()[1]])
        # Day 2 sees the Carpenters, not the Still.
        out = workshop_map_from_store(self.store, 2400, 3599)
        self.assertEqual(out, {
            (93, 105, 175): {"id": 7, "kind": "Carpenters"}})
        # Day 3 sees the Still, not the demolished Carpenters.
        out = workshop_map_from_store(self.store, 3600, 4799)
        self.assertEqual(out, {
            (95, 108, 175): {"id": 8, "kind": "Still"}})
        # Day 1 sees the Carpenters only (the Still is not built).
        out = workshop_map_from_store(self.store, 0, 1199)
        self.assertEqual(out, {
            (93, 105, 175): {"id": 7, "kind": "Carpenters"}})

    def test_missing_store_and_missing_method_are_empty(self):
        from dfagent_harness.day_events import (
            workshop_map_from_store)
        self.assertEqual(workshop_map_from_store(None, 0, 1199), {})
        self.assertEqual(
            workshop_map_from_store(object(), 0, 1199), {})

    def test_malformed_rows_skipped(self):
        from dfagent_harness.day_events import (
            workshop_map_from_store)

        class StubStore:
            def buildings_in_range(self, start, end):
                return [
                    "not a dict",
                    {"id": 7, "type": "Workshop",
                     "subtype": "Carpenters"},  # no centre
                    {"id": 8, "type": "Workshop",
                     "subtype": "Still",
                     "center": [95, 108]},  # short centre
                    {"id": 9, "type": "Workshop",
                     "subtype": "Kitchen",
                     "center": [97, 110, 175]},
                    {"id": "10", "type": "Workshop",
                     "subtype": "Masons",
                     "center": [98, 111, 175]},  # str id
                    {"type": "Workshop", "subtype": "Craftsdwarfs",
                     "center": [99, 112, 175]},  # no id
                ]

        out = workshop_map_from_store(StubStore(), 0, 10000)
        self.assertEqual(out, {
            (97, 110, 175): {"id": 9, "kind": "Kitchen"}})

    def test_non_list_history_is_empty(self):
        from dfagent_harness.day_events import (
            workshop_map_from_store)

        class StubStore:
            def buildings_in_range(self, start, end):
                return "not a list"

        self.assertEqual(workshop_map_from_store(StubStore(), 0, 9),
                         {})


if __name__ == "__main__":
    unittest.main()

class FakeStore:
    """Minimal Store stand-in: unit history only."""

    def __init__(self):
        self._units = {}

    def add_unit(self, uid, tick, **fields):
        sample = {"tick": tick, "unit_id": uid}
        sample.update(fields)
        self._units.setdefault(uid, []).append(sample)

    def unit_history(self, uid, limit=None):
        rows = sorted(self._units.get(uid, []),
                      key=lambda s: s["tick"])
        return list(rows[-limit:] if limit else rows)


class TestBirthRedating(unittest.TestCase):
    """A birth is first OBSERVED days after it happened
    (334-01-07/08, S2: Kib Logemabras): the sampler back-dates
    the observation to the missed day's end while the bus stamps
    the live detection tick, so the same birth lands in two days'
    feeds. The reader re-dates the citizen_new arrival and the
    birth report to the baby's first Store sample."""

    MOTHER = 101
    BABY = 201
    BIRTH_TEXT = ("Bëmbul Test, Fish Cleaner has given birth "
                  "to a girl.")

    def _store(self, baby_first=100799, child_rels=True,
               older_child_first=None):
        store = FakeStore()
        # The mother's samples: before the birth (no child) and
        # at the end of the day before DAY (carrying the child).
        store.add_unit(self.MOTHER, absolute_tick(125, 99600),
                       name="Bëmbul Test", relations=[])
        rels = []
        if child_rels:
            rels.append({"unit_id": self.BABY, "type": "child",
                         "name": "Kib Testbaby", "in_fort": True})
        if older_child_first is not None:
            rels.append({"unit_id": 202, "type": "child",
                         "name": "Old Testbaby", "in_fort": True})
        store.add_unit(self.MOTHER, absolute_tick(125, 100799),
                       name="Bëmbul Test", relations=rels)
        # The baby's first sample (the missed day's end).
        store.add_unit(self.BABY, absolute_tick(125, baby_first),
                       name="Kib Testbaby")
        if older_child_first is not None:
            store.add_unit(202,
                           absolute_tick(125, older_child_first),
                           name="Old Testbaby")
        return store

    def _events(self):
        return [
            _event("citizen_new", 101000, unit_id=self.BABY,
                   name="Kib Testbaby", profession="Dwarven Baby"),
            _event("report", 101001, text=self.BIRTH_TEXT),
        ]

    def _names(self):
        return {self.MOTHER: "Bëmbul Test"}

    def test_citizen_new_redated_to_first_sample_day(self):
        path = _write(self._events())
        store = self._store()
        day = read_day_events(path, 125, DAY, names=self._names(),
                              store=store)
        self.assertEqual(day["arrivals"], [])
        prev = read_day_events(path, 125, 99600,
                               names=self._names(), store=store)
        self.assertEqual(prev["arrivals"], [
            {"name": "Kib Testbaby", "profession": "Dwarven Baby"}])

    def test_birth_report_redated_to_first_sample_day(self):
        path = _write(self._events())
        store = self._store()
        day = read_day_events(path, 125, DAY, names=self._names(),
                              store=store)
        self.assertEqual(day["reports"], [])
        prev = read_day_events(path, 125, 99600,
                               names=self._names(), store=store)
        self.assertEqual(prev["reports"], [self.BIRTH_TEXT])

    def test_genuine_same_day_arrival_unchanged(self):
        # First sample on the detection day: the arrival stays.
        path = _write(self._events())
        store = self._store(baby_first=101000)
        day = read_day_events(path, 125, DAY, names=self._names(),
                              store=store)
        self.assertEqual(day["arrivals"], [
            {"name": "Kib Testbaby", "profession": "Dwarven Baby"}])

    def test_birth_report_without_child_keeps_tick_day(self):
        # No child in the Store: the mother never resolves to a
        # baby, so the report keeps its tick day.
        path = _write(self._events())
        store = self._store(child_rels=False)
        day = read_day_events(path, 125, DAY, names=self._names(),
                              store=store)
        self.assertEqual(day["reports"], [self.BIRTH_TEXT])

    def test_birth_report_older_sibling_keeps_tick_day(self):
        # Same-day birth+death: the newborn was never sampled, so
        # the youngest resolved child is an older sibling — its
        # first sample is far before the report, outside the
        # legitimate lag, so the re-date is refused.
        path = _write(self._events())
        store = self._store(child_rels=False,
                            older_child_first=50000)
        day = read_day_events(path, 125, DAY, names=self._names(),
                              store=store)
        self.assertEqual(day["reports"], [self.BIRTH_TEXT])

    def test_no_store_keeps_tick_day(self):
        # Fail-open: without a Store there is no first sample to
        # re-date from.
        path = _write(self._events())
        day = read_day_events(path, 125, DAY, names=self._names())
        self.assertEqual(day["arrivals"], [
            {"name": "Kib Testbaby", "profession": "Dwarven Baby"}])
        self.assertEqual(day["reports"], [self.BIRTH_TEXT])

    def test_non_dict_data_is_skipped_not_a_crash(self):
        path = _write([
            {"type": "report", "tick": 100900, "year": 125,
             "data": "not a dict"},
            _event("report", 100901, text="A caravan has arrived."),
        ])
        out = read_day_events(path, 125, DAY)
        self.assertEqual(out["reports"], ["A caravan has arrived."])

    def test_non_string_report_text_is_skipped_not_a_crash(self):
        # A report (or cancellation) whose text is not a string
        # must be skipped, not crash: the birth re-date reads the
        # text before the day window, so an out-of-day one would
        # crash there, and an in-day one in the report branch.
        path = _write([
            {"type": "report", "tick": 99600, "year": 125,
             "data": {"text": 12345}},
            {"type": "report", "tick": 100901, "year": 125,
             "data": {"text": ["not", "a", "string"]}},
            {"type": "job_cancelled", "tick": 100902, "year": 125,
             "data": {"text": {"not": "a string"}}},
            _event("report", 100903, text="A caravan has arrived."),
        ])
        out = read_day_events(path, 125, DAY)
        self.assertEqual(out["reports"], ["A caravan has arrived."])
        self.assertEqual(out["cancellations"], [])


class TestReportKind(unittest.TestCase):
    """Announcement classification reads the game's type first
    (reports.lua / watch.lua resolve df.announcement_type to the
    entry's ``announcement_type`` name) and falls back to the
    report text when the type is absent or malformed."""

    def test_mood_detected_via_type_with_reworded_text(self):
        # A reworded mood announcement carries none of the old
        # substrings ("strange mood", "has claimed", "artifact") —
        # the old code dropped it as noise. The type still says
        # mood, because the game knows.
        self.assertEqual(
            report_kind("Urist McUrist has been possessed by an idea!",
                        "STRANGE_MOOD"),
            "mood")
        self.assertEqual(
            report_kind("Urist McUrist has taken up a workshop.",
                        "MOOD_BUILDING_CLAIMED"),
            "mood")
        self.assertEqual(
            report_kind("Urist McUrist has finished something odd.",
                        "MADE_ARTIFACT"),
            "mood")

    def test_ambush_with_artifact_text_is_not_a_mood(self):
        # The type wins over the text: an ambush report mentioning
        # an artifact is an ambush, not a mood.
        self.assertEqual(
            report_kind("The thief has stolen the artifact!",
                        "AMBUSH_THIEF"),
            "ambush")
        self.assertEqual(
            report_kind("A goblin has stolen the artifact!",
                        "AMBUSH_AMBUSHER"),
            "ambush")

    def test_siege_has_no_game_type_and_stays_substring(self):
        # Live-grounded: df.announcement_type 0-338 holds no
        # SIEGE_* value, so no type can ever say "siege" — the
        # prose still does.
        self.assertFalse(any(k.startswith("SIEGE")
                             for k in _ANNOUNCEMENT_KIND_BY_TYPE))
        self.assertEqual(
            report_kind("The siege has begun!", None), "siege")
        self.assertEqual(
            report_kind("A vile force of darkness has arrived!",
                        "AMBUSH_AMBUSHER"),
            "ambush")

    def test_missing_type_falls_back_to_substring(self):
        # Old collects carry no type: the mood is still detected,
        # exactly as before.
        self.assertEqual(
            report_kind("Urist has been possessed by a strange mood!",
                        None),
            "mood")
        self.assertEqual(
            report_kind("Urist has claimed a Craftsdwarf's Workshop.",
                        None),
            "mood")
        self.assertEqual(
            report_kind("Urist has created a masterful artifact!",
                        None),
            "mood")

    def test_malformed_type_falls_back_to_substring(self):
        # Malformed-input table (standing rule): a number (the raw
        # ``type`` field), a blank, a bool, a list, an unknown name
        # — all degrade to the substring match, never a raise, never
        # a silent miss where the old code caught it.
        for bad in (270, "", "   ", True, ["STRANGE_MOOD"], 3.5,
                    "NOT_A_REAL_TYPE"):
            with self.subTest(bad=bad):
                self.assertEqual(
                    report_kind("Urist has been possessed by a strange "
                                "mood!", bad),
                    "mood")
                self.assertEqual(
                    report_kind("It has started raining.", bad),
                    "weather")
                self.assertIsNone(
                    report_kind("The stray dog misses the hoary marmot!",
                                bad))

    def test_weather_via_type(self):
        self.assertEqual(
            report_kind("Something else entirely.",
                        "WEATHER_BECOMES_RAIN"),
            "weather")
        self.assertEqual(
            report_kind("Something else entirely.", "SEASON_SUMMER"),
            "weather")

    def test_combat_chatter_with_type_still_dropped(self):
        self.assertIsNone(
            report_kind("The stray dog misses the hoary marmot!",
                        "COMBAT_DODGE"))
        self.assertIsNone(report_kind("ashen item.", None))
        self.assertIsNone(report_kind(None, "STRANGE_MOOD"))
        self.assertIsNone(report_kind(12345, "STRANGE_MOOD"))

    def test_cancel_type_is_not_a_report_kind(self):
        # CANCEL_JOB is deliberately unmapped: a cancellation
        # belongs in the cancellations bucket, not in reports.
        self.assertIsNone(
            report_kind("Udil cancels Construct Building: Needs logs",
                        "CANCEL_JOB"))

    def test_insanity_types_map_to_mood(self):
        # Live-grounded (1003-announcement corpus, fort
        # region2-00125-04-12-00129-07-03; see
        # proof/mood-detection-announcement-type/PROOF.md):
        # melancholy + "stark raving mad" ->
        # CITIZEN_LOST_TO_STRESS (180, 7/7 hits), berserk ->
        # BERSERK_CITIZEN (94, 2/2). None of these texts carries a
        # mood substring, so the type is what puts them in the feed.
        self.assertEqual(
            report_kind("Lòr Mebzuthkin, Carpenter is stricken by "
                        "melancholy!", "CITIZEN_LOST_TO_STRESS"),
            "mood")
        self.assertEqual(
            report_kind("Bomrek Bêngengkadol, Herbalist has gone stark "
                        "raving mad!", "CITIZEN_LOST_TO_STRESS"),
            "mood")
        self.assertEqual(
            report_kind("Äs Oslanlumash, Miner has gone berserk!",
                        "BERSERK_CITIZEN"),
            "mood")

    def test_insanity_adjacent_types_stay_unmapped(self):
        # Deliberately excluded: stressed is not insane, a tantrum
        # is not insanity, and the possessed tantrum is neither.
        # None of these texts carries a mood substring either, so
        # the feed still drops them.
        for name in ("STRESSED_CITIZEN", "CITIZEN_TANTRUM",
                     "POSSESSED_TANTRUM"):
            with self.subTest(name=name):
                self.assertIsNone(
                    report_kind("Urist McUrist is throwing a tantrum!",
                                name))

    def test_numeric_insanity_type_falls_back_to_substring(self):
        # _coerce_announcement_type accepts name strings only: a
        # raw numeric type (180/94) is not a type and falls back to
        # the text, never a raise. The Lua side resolves names, so
        # this is the malformed-row path, not the live one.
        self.assertIsNone(
            report_kind("Äs Oslanlumash, Miner has gone berserk!", 94))
        self.assertIsNone(
            report_kind("Bomrek Bêngengkadol, Herbalist has gone stark "
                        "raving mad!", 180))


class TestReadDayEventsAnnouncementType(unittest.TestCase):
    def test_typed_mood_report_is_kept_verbatim(self):
        # The type carries the kind; the text field is unchanged.
        text = "Urist McUrist has been possessed by an idea!"
        path = _write([
            _event("report", 100900, text=text,
                   announcement_type="STRANGE_MOOD"),
        ])
        out = read_day_events(path, 125, DAY)
        self.assertEqual(out["reports"], [text])
        self.assertEqual(out["dropped_reports"], 0)

    def test_untyped_mood_report_still_kept(self):
        path = _write([
            _event("report", 100900, text=(
                "Urist has been possessed by a strange mood!")),
        ])
        out = read_day_events(path, 125, DAY)
        self.assertEqual(
            out["reports"],
            ["Urist has been possessed by a strange mood!"])

    def test_typed_weather_goes_to_weather_not_reports(self):
        path = _write([
            _event("report", 100900, text="Something else entirely.",
                   announcement_type="WEATHER_BECOMES_RAIN"),
        ])
        out = read_day_events(path, 125, DAY)
        self.assertEqual(out["weather"], ["Something else entirely."])
        self.assertEqual(out["reports"], [])

    def test_malformed_type_on_bus_event_falls_back(self):
        path = _write([
            _event("report", 100900, text=(
                "Urist has been possessed by a strange mood!"),
                   announcement_type=270),
            _event("report", 100901, text="The stray dog misses!",
                   announcement_type=""),
        ])
        out = read_day_events(path, 125, DAY)
        self.assertEqual(
            out["reports"],
            ["Urist has been possessed by a strange mood!"])
        self.assertEqual(out["dropped_reports"], 1)

    def test_watch_log_report_carries_type(self):
        # The watcher path (watch.lua) carries the type into the
        # raw log, and the reader classifies by it there too.
        bus = _write([])
        raw = _write_raw([
            _raw("REPORT", 100900, index=5,
                 text="Urist McUrist has been possessed by an idea!",
                 announcement_type="STRANGE_MOOD"),
            _raw("REPORT", 100901, index=6,
                 text="The thief has stolen the artifact!",
                 announcement_type="AMBUSH_THIEF"),
        ])
        out = read_day_events(bus, 125, DAY, watch_log_path=raw)
        self.assertEqual(out["reports"], [
            "Urist McUrist has been possessed by an idea!",
            "The thief has stolen the artifact!",
        ])
        self.assertEqual(out["dropped_reports"], 0)
