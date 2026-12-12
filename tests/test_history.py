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
    build_year_summary,
    causal_links,
    history_dir,
    list_season_records,
    query_history,
    query_year_summaries,
    read_season_record,
    render_season_markdown,
    search_history,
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


class TestYearSummary(unittest.TestCase):
    """Yearly rolling summaries (R2-27 yearly half): derived from
    the season records, never persisted."""

    def _year_125(self):
        spring = _spring_125()
        summer = build_season_record(
            125, "Summer", population_start=9, population_end=9,
            stocks_start={"drink": 64, "food": 93, "wood": 86},
            stocks_end={"drink": 40, "food": 80, "wood": 90},
            events=[{"kind": "caravan", "tick": 150000}],
            buildings=[{"kind": "Still", "count": 1},
                       {"kind": "Bed", "count": 3}],
            jobs={"completed": 10, "failed": 1,
                  "by_type": {"brew": 4, "make_bed": 3}})
        autumn = build_season_record(
            125, "Autumn", population_start=9, population_end=11,
            stocks_start={"drink": 40, "food": 80, "wood": 90},
            stocks_end={"drink": 55, "food": 120, "wood": 95},
            events=[{"kind": "arrival", "tick": 210000,
                     "dwarf": "Kib"},
                    {"kind": "arrival", "tick": 220000,
                     "dwarf": "Logem"}],
            jobs={"completed": 5, "failed": 0, "by_type": {}})
        winter = build_season_record(
            125, "Winter", population_start=11, population_end=11,
            stocks_start={"drink": 55, "food": 120, "wood": 95},
            stocks_end={"drink": 30, "food": 60, "wood": 95},
            jobs={"completed": 2, "failed": 3,
                  "by_type": {"brew": 1}})
        return [spring, summer, autumn, winter]

    def test_full_year_aggregates(self):
        # Shuffled input: the rollup sorts by season itself.
        records = self._year_125()
        out = build_year_summary(
            [records[2], records[0], records[3], records[1]])
        self.assertEqual(out["year"], 125)
        self.assertEqual(out["seasons"],
                         ["Spring", "Summer", "Autumn", "Winter"])
        self.assertEqual(out["seasons_complete"], 4)
        self.assertTrue(out["complete"])
        self.assertFalse(out["partial"])
        self.assertEqual(out["population"], {"start": 7, "end": 11})
        self.assertEqual(out["stocks"]["start"]["drink"], 60)
        self.assertEqual(out["stocks"]["end"]["drink"], 30)
        self.assertEqual(out["event_counts"],
                         {"arrival": 3, "caravan": 1, "death": 1})
        self.assertEqual(out["event_total"], 5)
        self.assertFalse(out["eventless"])
        self.assertEqual(out["buildings"],
                         [{"kind": "Bed", "count": 3},
                          {"kind": "Still", "count": 2}])
        self.assertEqual(out["jobs"]["completed"], 58)
        self.assertEqual(out["jobs"]["failed"], 6)
        self.assertEqual(out["jobs"]["by_type"],
                         {"brew": 17, "make_bed": 3})
        self.assertEqual(set(out["season_summaries"]),
                         {"Spring", "Summer", "Autumn", "Winter"})
        self.assertEqual(
            out["summary"],
            "Year 125: 7 to 11 citizens, drink 60 to 30; "
            "3 arrivals, 1 caravan, 1 death.")

    def test_partial_year_names_recorded_seasons(self):
        out = build_year_summary(self._year_125()[:1])
        self.assertFalse(out["complete"])
        self.assertTrue(out["partial"])
        self.assertEqual(out["seasons"], ["Spring"])
        self.assertIn("(partial year: Spring recorded)",
                      out["summary"])

    def test_partial_season_makes_year_partial(self):
        records = self._year_125()
        records[3] = build_season_record(
            125, "Winter", tick_end=350000, partial=True,
            population_start=11, population_end=11)
        out = build_year_summary(records)
        self.assertEqual(out["seasons_complete"], 3)
        self.assertTrue(out["partial"])

    def test_unknown_evidence_stays_none(self):
        # Earliest start / latest end are None: never backfilled
        # from a neighbouring season, never zero.
        spring = build_season_record(
            125, "Spring", population_end=9,
            stocks_end={"drink": 64})
        summer = build_season_record(
            125, "Summer", population_start=9,
            stocks_start={"drink": 64})
        out = build_year_summary([spring, summer])
        self.assertEqual(out["population"],
                         {"start": None, "end": None})
        self.assertIsNone(out["stocks"]["start"]["drink"])
        self.assertIsNone(out["stocks"]["end"]["drink"])
        self.assertTrue(out["eventless"])
        self.assertIn("population unknown", out["summary"])
        self.assertIn("nothing notable happened this year",
                      out["summary"])

    def test_malformed_records(self):
        spring = _spring_125()
        for bad, exc in [
                ("nope", TypeError), (None, TypeError),
                ([], ValueError), (["nope"], TypeError),
                ([spring, spring], ValueError),
                ([spring, build_season_record(126, "Spring")],
                 ValueError)]:
            with self.assertRaises(exc, msg=repr(bad)[:60]):
                build_year_summary(bad)

    def test_query_year_summaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            self.assertEqual(query_year_summaries(state), [])
            for record in self._year_125():
                write_season_record(state, record)
            write_season_record(
                state, build_season_record(126, "Spring",
                                           population_end=12))
            out = query_year_summaries(state)
            self.assertEqual([s["year"] for s in out], [125, 126])
            self.assertTrue(out[0]["complete"])
            self.assertTrue(out[1]["partial"])
            self.assertEqual(
                [s["year"] for s in
                 query_year_summaries(state, year=126)], [126])
            self.assertEqual(
                [s["year"] for s in
                 query_year_summaries(state, limit=1)], [126])
            self.assertEqual(
                query_year_summaries(state, year=999), [])
            for kwargs, exc in [({"year": 0}, ValueError),
                                ({"year": "125"}, TypeError),
                                ({"year": True}, TypeError),
                                ({"limit": 0}, ValueError),
                                ({"limit": "1"}, TypeError)]:
                with self.assertRaises(exc, msg=repr(kwargs)):
                    query_year_summaries(state, **kwargs)
            # Derived, not persisted: no yearly file appears, and
            # the season listing still reads cleanly.
            names = sorted(p.name for p in
                           (state / "history").glob("*.json"))
            self.assertEqual(len(names), 5)
            self.assertEqual(len(list_season_records(state)), 5)


class TestSearchHistory(unittest.TestCase):
    """General question retrieval (R2-27 retrieval half)."""

    def _state(self, tmp):
        state = Path(tmp)
        write_season_record(state, _spring_125())
        write_season_record(state, build_season_record(
            125, "Summer",
            events=[{"kind": "siege", "tick": 150000,
                     "detail": "A siege arrived"},
                    {"kind": "arrival", "tick": 151000,
                     "dwarf": "Logem Uzol\u00f2nul",
                     "detail": "Logem arrived"}],
            jobs={"completed": 3, "failed": 0,
                  "by_type": {"make_bed": 3}}))
        write_season_record(state, build_season_record(126, "Spring"))
        return state

    def test_question_finds_event_with_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = self._state(tmp)
            hits = search_history(state, "When did Urist die?")
            self.assertEqual(len(hits), 1)
            self.assertEqual((hits[0]["year"], hits[0]["season"]),
                             (125, "Spring"))
            self.assertEqual(hits[0]["matched_terms"],
                             ["urist", "death"])
            self.assertIn("events", hits[0]["matched_in"])
            self.assertEqual(
                [e["kind"] for e in hits[0]["events"]], ["death"])

    def test_every_term_must_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = self._state(tmp)
            # Moldath and siege live in different seasons: no hit,
            # never a near-miss dressed as an answer.
            self.assertEqual(
                search_history(state, "Moldath siege"), [])
            self.assertEqual(
                search_history(state, "Nobody died"), [])

    def test_accents_plurals_synonyms_and_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = self._state(tmp)
            hits = search_history(state, "uzolonul arrivals")
            self.assertEqual([(h["year"], h["season"]) for h in hits],
                             [(125, "Summer")])
            # Building + job-type vocabulary.
            hits = search_history(state, "still brew")
            self.assertEqual([(h["year"], h["season"]) for h in hits],
                             [(125, "Spring")])
            self.assertIn("buildings", hits[0]["matched_in"])
            self.assertEqual(
                [b["kind"] for b in hits[0]["buildings"]], ["Still"])
            hits = search_history(state, "make bed")
            self.assertEqual([(h["year"], h["season"]) for h in hits],
                             [(125, "Summer")])
            self.assertIn("jobs", hits[0]["matched_in"])

    def test_null_stock_never_matches_its_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            write_season_record(state, build_season_record(
                125, "Spring", population_end=7))
            # Summary says "drink unknown", so drink honestly
            # matches there; food/wood are null and unmentioned.
            self.assertEqual(search_history(state, "food"), [])
            self.assertEqual(
                len(search_history(state, "citizens")), 1)

    def test_filters_and_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = self._state(tmp)
            self.assertEqual(
                len(search_history(state, "spring")), 2)
            self.assertEqual(
                len(search_history(state, "spring", year=126)), 1)
            hits = search_history(state, "spring", limit=1)
            self.assertEqual([(h["year"], h["season"]) for h in hits],
                             [(126, "Spring")])
            self.assertEqual(
                search_history(state, "spring", season="Summer"), [])

    def test_malformed_questions(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = self._state(tmp)
            for bad, exc in [(None, TypeError), (42, TypeError),
                             (["death"], TypeError),
                             ("", ValueError), ("   ", ValueError),
                             ("when did it happen?", ValueError),
                             ("x " * 300, ValueError),
                             (" ".join(f"t{i}" for i in range(21)),
                              ValueError)]:
                with self.assertRaises(exc, msg=repr(bad)[:50]):
                    search_history(state, bad)
            for kwargs, exc in [({"year": 0}, ValueError),
                                ({"year": True}, TypeError),
                                ({"season": "Monsoon"}, ValueError),
                                ({"limit": 0}, ValueError)]:
                with self.assertRaises(exc, msg=repr(kwargs)):
                    search_history(state, "death", **kwargs)


class TestCausalLinks(unittest.TestCase):
    """Causal linking (R2-27 causal half, first slice).

    Event shapes are live-grounded: distress detail is the
    _distress_for "thirst timer N (drink trigger M)" string,
    completion detail is the job_completed job_type ("Drink2"),
    caravan/departure carry caravan_id, arrivals/deaths carry
    unit_id (the shapes _season_bus_events now preserves).
    """

    def _state(self, tmp):
        state = Path(tmp)
        write_season_record(state, build_season_record(
            125, "Winter", events=[
                {"kind": "arrival", "tick": 310000, "unit_id": 7,
                 "dwarf": "Urist"},
                {"kind": "distress", "tick": 320000, "unit_id": 7,
                 "dwarf": "Urist",
                 "detail": "thirst timer 31000 "
                           "(drink trigger 20000)"},
                {"kind": "distress", "tick": 330000, "unit_id": 7,
                 "dwarf": "Urist",
                 "detail": "thirst timer 41000 "
                           "(drink trigger 20000)"},
                {"kind": "completion", "tick": 331000, "unit_id": 7,
                 "detail": "Drink2"},
                {"kind": "completion", "tick": 332000, "unit_id": 7,
                 "detail": "MakeBed"},
                {"kind": "caravan", "tick": 340000,
                 "caravan_id": 3,
                 "detail": "Human caravan at the depot"},
            ]))
        write_season_record(state, build_season_record(
            126, "Spring", events=[
                {"kind": "departure", "tick": 5000,
                 "caravan_id": 3,
                 "detail": "Human caravan leaving"},
                {"kind": "death", "tick": 6000, "unit_id": 7,
                 "dwarf": "Urist", "detail": "bled out"},
                {"kind": "siege", "tick": 10000,
                 "detail": "A siege arrived"},
                {"kind": "death", "tick": 12000, "unit_id": 9,
                 "dwarf": "Logem", "detail": "shot"},
                {"kind": "death", "tick": 90000, "unit_id": 10,
                 "dwarf": "Moldath", "detail": "old age"},
            ]))
        return state

    def test_links_across_seasons_with_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            links = causal_links(self._state(tmp))
            by_rel = {}
            for link in links:
                by_rel.setdefault(link["relation"], []).append(link)
            # Need relief: nearest thirst distress -> Drink2 only;
            # the MakeBed completion is not relief.
            relief = by_rel["need_relieved"]
            self.assertEqual(len(relief), 1)
            self.assertEqual(relief[0]["cause"]["tick"], 330000)
            self.assertEqual(relief[0]["effect"]["detail"],
                             "Drink2")
            self.assertEqual(relief[0]["strength"], "same_unit")
            self.assertEqual(relief[0]["tick_gap"], 1000)
            # Distress -> death crosses the year rollover and
            # links the NEAREST distress, not both.
            death = by_rel["distress_preceded_death"]
            self.assertEqual(len(death), 1)
            self.assertEqual(
                (death[0]["cause"]["year"],
                 death[0]["cause"]["season"]), (125, "Winter"))
            self.assertEqual(
                (death[0]["effect"]["year"],
                 death[0]["effect"]["season"]), (126, "Spring"))
            # Caravan identity survives the season boundary.
            caravan = by_rel["caravan_visit_outcome"]
            self.assertEqual(len(caravan), 1)
            self.assertEqual(caravan[0]["strength"],
                             "same_caravan")
            self.assertEqual(caravan[0]["cause"]["caravan_id"], 3)
            # Siege window: the near death is a temporal-only
            # candidate; the far death (old age) gets no link.
            siege = by_rel["death_during_siege_window"]
            self.assertEqual(len(siege), 1)
            self.assertEqual(siege[0]["effect"]["unit_id"], 9)
            self.assertEqual(siege[0]["strength"],
                             "temporal_only")
            # Arrival -> later death is a precondition chain.
            later = by_rel["same_unit_later"]
            self.assertEqual(
                [(link["effect"]["kind"]) for link in later],
                ["distress", "distress", "death"])
            self.assertTrue(all(
                link["strength"] == "precondition"
                for link in later))
            # Chronological by effect.
            effects = [(link["effect"]["year"],
                        link["effect"]["tick"]) for link in links]
            self.assertEqual(effects, sorted(effects))

    def test_no_identity_no_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            write_season_record(state, build_season_record(
                125, "Spring", events=[
                    # Named cause, id-only effect: unprovable.
                    {"kind": "distress", "tick": 1000,
                     "dwarf": "Urist",
                     "detail": "thirst timer 31000 "
                               "(drink trigger 20000)"},
                    {"kind": "death", "tick": 2000, "unit_id": 7},
                    # Different unit entirely.
                    {"kind": "distress", "tick": 3000,
                     "unit_id": 8,
                     "detail": "hunger timer 51000 "
                               "(eat trigger 40000)"},
                    {"kind": "death", "tick": 4000, "unit_id": 7},
                    # Caravan ids that differ never link.
                    {"kind": "caravan", "tick": 5000,
                     "caravan_id": 1},
                    {"kind": "departure", "tick": 6000,
                     "caravan_id": 2},
                ]))
            self.assertEqual(causal_links(state), [])

    def test_sequence_caravan_and_name_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            write_season_record(state, build_season_record(
                125, "Autumn", events=[
                    {"kind": "caravan", "tick": 210000,
                     "detail": "Dwarven caravan at the depot"},
                    {"kind": "trade", "tick": 220000,
                     "detail": "Traded with the dwarves"},
                    {"kind": "mood", "tick": 230000,
                     "dwarf": "Logem"},
                    {"kind": "cancellation", "tick": 240000,
                     "dwarf": "Logem",
                     "detail": "Logem cancels Construct "
                               "Artifact"},
                ]))
            links = causal_links(state)
            by_rel = {link["relation"]: link for link in links}
            self.assertEqual(
                by_rel["caravan_visit_outcome"]["strength"],
                "sequence")
            self.assertEqual(
                by_rel["mood_outcome"]["effect"]["kind"],
                "cancellation")

    def test_filters_limit_and_malformed(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = self._state(tmp)
            self.assertEqual(
                [link["relation"] for link in causal_links(
                    state, kind="departure")],
                ["caravan_visit_outcome"])
            self.assertTrue(all(
                link["effect"]["year"] == 126
                for link in causal_links(state, year=126)))
            self.assertTrue(all(
                7 in (link["cause"].get("unit_id"),
                      link["effect"].get("unit_id"))
                for link in causal_links(state, dwarf=7)))
            self.assertEqual(
                len(causal_links(state, dwarf="Urist")),
                len(causal_links(state, dwarf=7)))
            self.assertEqual(
                len(causal_links(state, limit=1)), 1)
            self.assertEqual(causal_links(state, year=999), [])
            for kwargs, exc in [({"year": 0}, ValueError),
                                ({"year": True}, TypeError),
                                ({"season": "Monsoon"}, ValueError),
                                ({"kind": "party"}, ValueError),
                                ({"dwarf": ""}, ValueError),
                                ({"dwarf": -1}, ValueError),
                                ({"dwarf": 1.5}, TypeError),
                                ({"limit": 0}, ValueError)]:
                with self.assertRaises(exc, msg=repr(kwargs)):
                    causal_links(state, **kwargs)
            # Derived, not persisted.
            names = sorted(p.name for p in
                           (state / "history").glob("*.json"))
            self.assertEqual(len(names), 2)


if __name__ == "__main__":
    unittest.main()
