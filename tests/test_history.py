"""Offline tests for fortress history (history.py).

Pure logic over plain data: no game, no daemon, no RPC. The live
proof (season-boundary and run-end writes on a real fort, and
GET /v1/history against a real daemon state dir) happens after
the coordinator merges this work.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.history import (  # noqa: E402
    SeasonTracker,
    build_season_record,
    history_dir,
    list_season_records,
    query_history,
    read_season_record,
    render_season_markdown,
    season_filename,
    season_index,
    season_key,
    season_of_year_tick,
    season_tick_range,
    validate_season_record,
    write_season_record,
)


def _spring_125(**overrides):
    """A complete Spring 125 record with one arrival and one death."""
    kwargs = {
        "population_start": 7,
        "population_end": 9,
        "stocks_start": {"drink": 60, "food": 0, "wood": 3},
        "stocks_end": {"drink": 64, "food": 93, "wood": 86},
        "events": [
            {"kind": "arrival", "tick": 12345, "dwarf": "Moldath",
             "detail": "Moldath arrived as a migrant"},
            {"kind": "death", "tick": 54321, "dwarf": "Urist",
             "detail": "Urist died: bled out"},
        ],
        "buildings": [{"kind": "Still", "count": 1}],
        "jobs": {"completed": 41, "failed": 2,
                 "by_type": {"brew": 12}},
    }
    kwargs.update(overrides)
    return build_season_record(125, "Spring", **kwargs)


class TestSeasonArithmetic(unittest.TestCase):
    def test_season_boundaries(self):
        self.assertEqual(season_of_year_tick(0), "Spring")
        self.assertEqual(season_of_year_tick(100799), "Spring")
        self.assertEqual(season_of_year_tick(100800), "Summer")
        self.assertEqual(season_of_year_tick(201599), "Summer")
        self.assertEqual(season_of_year_tick(201600), "Autumn")
        self.assertEqual(season_of_year_tick(302399), "Autumn")
        self.assertEqual(season_of_year_tick(302400), "Winter")
        self.assertEqual(season_of_year_tick(403199), "Winter")

    def test_season_tick_range(self):
        self.assertEqual(season_tick_range(0), (0, 100799))
        self.assertEqual(season_tick_range(100799), (0, 100799))
        self.assertEqual(season_tick_range(100800), (100800, 201599))
        self.assertEqual(season_tick_range(403199), (302400, 403199))

    def test_season_key(self):
        self.assertEqual(season_key(125, 0), (125, "Spring"))
        self.assertEqual(season_key(126, 100800), (126, "Summer"))

    def test_season_key_bad_year(self):
        with self.assertRaises(ValueError):
            season_key(0, 0)
        with self.assertRaises(TypeError):
            season_key("125", 0)

    def test_season_of_tick_bad_tick(self):
        with self.assertRaises(ValueError):
            season_of_year_tick(403200)
        with self.assertRaises(ValueError):
            season_of_year_tick(-1)
        with self.assertRaises(TypeError):
            season_of_year_tick(True)

    def test_season_index(self):
        self.assertEqual(season_index("Spring"), 0)
        self.assertEqual(season_index("Winter"), 3)
        with self.assertRaises(ValueError):
            season_index("Monsoon")


class TestSeasonTracker(unittest.TestCase):
    def test_first_observe_returns_none(self):
        tracker = SeasonTracker()
        self.assertIsNone(tracker.observe(125, 0))
        self.assertEqual(tracker.current_key(), (125, "Spring"))

    def test_same_season_returns_none(self):
        tracker = SeasonTracker()
        tracker.observe(125, 0)
        self.assertIsNone(tracker.observe(125, 50000))
        self.assertIsNone(tracker.observe(125, 100799))

    def test_change_returns_ended_season(self):
        tracker = SeasonTracker()
        tracker.observe(125, 50000)
        self.assertEqual(tracker.observe(125, 100800),
                         (125, "Spring"))
        self.assertEqual(tracker.current_key(), (125, "Summer"))
        self.assertIsNone(tracker.observe(125, 150000))

    def test_year_rollover_closes_winter(self):
        tracker = SeasonTracker()
        tracker.observe(125, 400000)
        self.assertEqual(tracker.observe(126, 0), (125, "Winter"))
        self.assertEqual(tracker.current_key(), (126, "Spring"))

    def test_reset(self):
        tracker = SeasonTracker()
        tracker.observe(125, 0)
        tracker.reset()
        self.assertIsNone(tracker.current_key())
        self.assertIsNone(tracker.observe(125, 100800))

    def test_seed_closes_on_next_season(self):
        # LP-8: a restart across a boundary seeds the previous
        # season from the partial record, so the first observe in
        # the new season closes it.
        tracker = SeasonTracker()
        tracker.seed(126, "Spring")
        self.assertEqual(tracker.current_key(), (126, "Spring"))
        self.assertEqual(tracker.observe(126, 100800),
                         (126, "Spring"))
        self.assertEqual(tracker.current_key(), (126, "Summer"))

    def test_seed_same_season_returns_none(self):
        tracker = SeasonTracker()
        tracker.seed(126, "Spring")
        self.assertIsNone(tracker.observe(126, 50000))

    def test_seed_rejects_bad_input(self):
        tracker = SeasonTracker()
        with self.assertRaises(ValueError):
            tracker.seed(126, "Monsoon")
        with self.assertRaises(ValueError):
            tracker.seed(0, "Spring")


class TestBuildSeasonRecord(unittest.TestCase):
    def test_full_record(self):
        record = _spring_125()
        self.assertEqual(record["version"], 1)
        self.assertEqual(record["year"], 125)
        self.assertEqual(record["season"], "Spring")
        self.assertEqual(record["tick_start"], 0)
        self.assertEqual(record["tick_end"], 100799)
        self.assertFalse(record["partial"])
        self.assertFalse(record["eventless"])
        self.assertEqual(record["population"],
                         {"start": 7, "end": 9})
        self.assertEqual(record["stocks"]["end"]["drink"], 64)
        self.assertEqual(len(record["events"]), 2)
        self.assertEqual(record["events"][0]["kind"], "arrival")
        self.assertIn("Spring 125", record["summary"])
        self.assertIn("7 to 9 citizens", record["summary"])

    def test_events_sorted_by_tick(self):
        record = _spring_125(events=[
            {"kind": "death", "tick": 90000, "dwarf": "Urist"},
            {"kind": "arrival", "tick": 1000, "dwarf": "Moldath"},
        ])
        self.assertEqual([e["tick"] for e in record["events"]],
                         [1000, 90000])

    def test_eventless_record_is_honest(self):
        record = build_season_record(125, "Summer")
        self.assertTrue(record["eventless"])
        self.assertEqual(record["events"], [])
        self.assertIn("nothing notable happened",
                      record["summary"])
        self.assertEqual(record["population"],
                         {"start": None, "end": None})
        self.assertEqual(record["stocks"]["start"],
                         {"drink": None, "food": None, "wood": None})

    def test_partial_record(self):
        record = _spring_125(tick_end=60000, partial=True)
        self.assertTrue(record["partial"])
        self.assertEqual(record["tick_end"], 60000)
        self.assertIn("(partial season)", record["summary"])

    def test_no_evidence_is_none_not_zero(self):
        record = build_season_record(125, "Autumn")
        self.assertIsNone(record["stocks"]["end"]["drink"])
        self.assertIsNone(record["population"]["end"])

    def test_malformed_inputs(self):
        cases = [
            ("bad year type",
             lambda: build_season_record("125", "Spring")),
            ("year zero",
             lambda: build_season_record(0, "Spring")),
            ("unknown season",
             lambda: build_season_record(125, "Monsoon")),
            ("tick_start after tick_end",
             lambda: build_season_record(
                 125, "Spring", tick_start=50000, tick_end=1000)),
            ("tick_start outside season",
             lambda: build_season_record(
                 125, "Spring", tick_start=100800)),
            ("tick_end outside season",
             lambda: build_season_record(
                 125, "Spring", tick_end=100800)),
            ("unknown event kind",
             lambda: build_season_record(
                 125, "Spring",
                 events=[{"kind": "party", "tick": 100}])),
            ("event tick outside range",
             lambda: build_season_record(
                 125, "Spring",
                 events=[{"kind": "death", "tick": 200000}])),
            ("event unknown key",
             lambda: build_season_record(
                 125, "Spring",
                 events=[{"kind": "death", "tick": 100,
                          "cause": "fell"}])),
            ("event not a dict",
             lambda: build_season_record(
                 125, "Spring", events=["death"])),
            ("negative population",
             lambda: build_season_record(
                 125, "Spring", population_end=-1)),
            ("bool as population",
             lambda: build_season_record(
                 125, "Spring", population_end=True)),
            ("negative stock",
             lambda: build_season_record(
                 125, "Spring", stocks_end={"drink": -5})),
            ("unknown stock key",
             lambda: build_season_record(
                 125, "Spring", stocks_end={"beer": 5})),
            ("building count zero",
             lambda: build_season_record(
                 125, "Spring",
                 buildings=[{"kind": "Still", "count": 0}])),
            ("negative jobs",
             lambda: build_season_record(
                 125, "Spring", jobs={"completed": -1})),
            ("jobs not a dict",
             lambda: build_season_record(125, "Spring", jobs=[1])),
            ("partial not a bool",
             lambda: build_season_record(
                 125, "Spring", partial="yes")),
        ]
        for name, fn in cases:
            with self.subTest(name=name):
                with self.assertRaises((TypeError, ValueError)):
                    fn()

    def test_validate_round_trip(self):
        record = _spring_125()
        clean = validate_season_record(record)
        self.assertEqual(clean, record)

    def test_validate_rejects_tampered_record(self):
        record = _spring_125()
        record["eventless"] = True
        with self.assertRaises(ValueError):
            validate_season_record(record)
        record = _spring_125()
        record["version"] = 2
        with self.assertRaises(ValueError):
            validate_season_record(record)
        record = _spring_125()
        record["extra"] = 1
        with self.assertRaises(ValueError):
            validate_season_record(record)
        with self.assertRaises(TypeError):
            validate_season_record(["not", "a", "dict"])


class TestRenderMarkdown(unittest.TestCase):
    def test_eventless_markdown(self):
        md = render_season_markdown(build_season_record(125, "Summer"))
        self.assertIn("## Summer 125", md)
        self.assertIn("Nothing notable happened this season.", md)
        self.assertIn("Population: unknown to unknown citizens.", md)

    def test_event_markdown(self):
        md = render_season_markdown(_spring_125())
        self.assertIn("## Spring 125", md)
        self.assertIn("arrival Moldath (tick 12345)", md)
        self.assertIn("death Urist (tick 54321)", md)
        self.assertIn("Buildings created: Still x1.", md)
        self.assertIn("Jobs: 41 completed, 2 failed.", md)
        self.assertIn("Stocks: drink 60 to 64", md)

    def test_partial_markdown(self):
        md = render_season_markdown(
            _spring_125(tick_end=60000, partial=True))
        self.assertIn("Partial season", md)


class TestFilesAndQuery(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_write_and_read_back(self):
        record = _spring_125()
        md_path, json_path = write_season_record(self.state_dir, record)
        self.assertTrue(md_path.exists())
        self.assertTrue(json_path.exists())
        self.assertEqual(json_path.parent, history_dir(self.state_dir))
        self.assertEqual(json_path.name, "125-spring.json")
        self.assertEqual(md_path.name, "125-spring.md")
        back = read_season_record(self.state_dir, 125, "Spring")
        self.assertEqual(back, record)
        self.assertIn("## Spring 125", md_path.read_text())
        stored = json.loads(json_path.read_text())
        self.assertEqual(stored, record)

    def test_missing_record_is_none(self):
        self.assertIsNone(
            read_season_record(self.state_dir, 125, "Spring"))
        self.assertEqual(list_season_records(self.state_dir), [])
        self.assertEqual(query_history(self.state_dir), [])

    def test_overwrite_guard(self):
        write_season_record(self.state_dir, _spring_125())
        with self.assertRaises(ValueError):
            write_season_record(self.state_dir, _spring_125())
        with self.assertRaises(ValueError):
            write_season_record(
                self.state_dir,
                _spring_125(tick_end=60000, partial=True))

    def test_partial_replaced_by_complete(self):
        write_season_record(
            self.state_dir, _spring_125(tick_end=60000, partial=True))
        back = read_season_record(self.state_dir, 125, "Spring")
        self.assertTrue(back["partial"])
        write_season_record(self.state_dir, _spring_125())
        back = read_season_record(self.state_dir, 125, "Spring")
        self.assertFalse(back["partial"])

    def test_partial_replaced_by_partial(self):
        arrival = [{"kind": "arrival", "tick": 12345,
                    "dwarf": "Moldath",
                    "detail": "Moldath arrived as a migrant"}]
        write_season_record(
            self.state_dir,
            _spring_125(tick_end=20000, partial=True, events=arrival))
        write_season_record(
            self.state_dir,
            _spring_125(tick_end=50000, partial=True, events=arrival))
        back = read_season_record(self.state_dir, 125, "Spring")
        self.assertEqual(back["tick_end"], 50000)

    def test_corrupt_file_raises(self):
        path = history_dir(self.state_dir)
        path.mkdir(parents=True)
        (path / "125-spring.json").write_text("{not json")
        with self.assertRaises(ValueError):
            read_season_record(self.state_dir, 125, "Spring")
        with self.assertRaises(ValueError):
            list_season_records(self.state_dir)

    def test_list_is_chronological(self):
        write_season_record(
            self.state_dir, build_season_record(126, "Spring"))
        write_season_record(self.state_dir, _spring_125())
        write_season_record(
            self.state_dir, build_season_record(125, "Summer"))
        records = list_season_records(self.state_dir)
        self.assertEqual(
            [(r["year"], r["season"]) for r in records],
            [(125, "Spring"), (125, "Summer"), (126, "Spring")])

    def test_query_filters(self):
        write_season_record(self.state_dir, _spring_125())
        write_season_record(
            self.state_dir, build_season_record(
                125, "Summer",
                events=[{"kind": "siege", "tick": 150000,
                         "detail": "A siege arrived"}]))
        write_season_record(
            self.state_dir, build_season_record(126, "Spring"))
        self.assertEqual(len(query_history(self.state_dir)), 3)
        self.assertEqual(
            len(query_history(self.state_dir, year=125)), 2)
        self.assertEqual(
            len(query_history(self.state_dir, season="Spring")), 2)
        self.assertEqual(
            len(query_history(self.state_dir, year=126,
                              season="Spring")), 1)
        deaths = query_history(self.state_dir, kind="death")
        self.assertEqual(len(deaths), 1)
        self.assertEqual(len(deaths[0]["events"]), 1)
        self.assertEqual(deaths[0]["events"][0]["kind"], "death")
        self.assertEqual(deaths[0]["population"],
                         {"start": 7, "end": 9})
        self.assertEqual(
            len(query_history(self.state_dir, kind="siege")), 1)
        self.assertEqual(
            len(query_history(self.state_dir, kind="mood")), 0)
        moldath = query_history(self.state_dir, dwarf="Moldath")
        self.assertEqual(len(moldath), 1)
        self.assertEqual(
            [e["kind"] for e in moldath[0]["events"]], ["arrival"])
        urist = query_history(self.state_dir, dwarf="Urist")
        self.assertEqual(len(urist), 1)
        self.assertEqual(
            [e["kind"] for e in urist[0]["events"]], ["death"])
        self.assertEqual(
            len(query_history(self.state_dir, dwarf="Nobody")), 0)

    def test_query_dwarf_by_unit_id(self):
        write_season_record(self.state_dir, _spring_125(
            events=[{"kind": "death", "tick": 100, "unit_id": 42,
                     "detail": "Fell"}]))
        self.assertEqual(
            len(query_history(self.state_dir, dwarf=42)), 1)
        self.assertEqual(
            len(query_history(self.state_dir, dwarf=43)), 0)

    def test_query_limit(self):
        write_season_record(self.state_dir, _spring_125())
        write_season_record(
            self.state_dir, build_season_record(125, "Summer"))
        write_season_record(
            self.state_dir, build_season_record(125, "Autumn"))
        last_two = query_history(self.state_dir, limit=2)
        self.assertEqual(
            [(r["year"], r["season"]) for r in last_two],
            [(125, "Summer"), (125, "Autumn")])

    def test_query_malformed_filters(self):
        with self.assertRaises(ValueError):
            query_history(self.state_dir, season="Monsoon")
        with self.assertRaises(ValueError):
            query_history(self.state_dir, kind="party")
        with self.assertRaises(ValueError):
            query_history(self.state_dir, year=0)
        with self.assertRaises(ValueError):
            query_history(self.state_dir, limit=0)
        with self.assertRaises(ValueError):
            query_history(self.state_dir, dwarf="")
        with self.assertRaises(ValueError):
            query_history(self.state_dir, dwarf=-1)
        with self.assertRaises(TypeError):
            query_history(self.state_dir, dwarf=["Moldath"])

    def test_season_filename(self):
        self.assertEqual(season_filename(125, "Spring"), "125-spring")
        self.assertEqual(season_filename(126, "Winter"), "126-winter")
        with self.assertRaises(ValueError):
            season_filename(125, "Monsoon")


if __name__ == "__main__":
    unittest.main()
