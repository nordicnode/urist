"""Offline tests for the absolute game clock (LP-14).

No game needed: the clock is pure arithmetic over the observe
status's (year, year_tick) pair. Covers the year-boundary advance
(403199 -> 0 with year +1 is forward, never a reload), genuine
reloads (same year lower tick; earlier year), the day-advance gate
across a boundary (the gate has the same wrap bug as the reload
check — fixing only the reload check would freeze sampling), and
the malformed-input table for the untrusted status/state parsers.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.clock import (  # noqa: E402
    TICKS_PER_YEAR, absolute_tick,
    absolute_tick_from_state, absolute_tick_from_status, day_index,
    is_reload, parse_clock, sample_decision, year_of, year_tick_of)


def _abs(year: int, year_tick: int) -> int:
    return year * TICKS_PER_YEAR + year_tick


class TestAbsoluteTick(unittest.TestCase):
    def test_year_boundary_advance_is_plus_one(self):
        # The LP-14 bug: 403199 -> 0 looked like the clock going
        # backwards. In absolute ticks it is +1.
        before = absolute_tick(127, TICKS_PER_YEAR - 1)
        after = absolute_tick(128, 0)
        self.assertEqual(after - before, 1)
        self.assertEqual(before, 51_609_599)
        self.assertEqual(after, 51_609_600)

    def test_first_tick_of_year_one(self):
        self.assertEqual(absolute_tick(1, 0), TICKS_PER_YEAR)

    def test_round_trip_through_year_parts(self):
        for year, tick in ((1, 0), (125, 72000), (127, 403199),
                           (128, 0), (128, 1199), (200, 403199)):
            a = absolute_tick(year, tick)
            self.assertEqual(year_of(a), year)
            self.assertEqual(year_tick_of(a), tick)
            self.assertEqual(absolute_tick(year_of(a),
                                           year_tick_of(a)), a)

    def test_rejects_bad_year(self):
        for bad in (0, -1, -125):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    absolute_tick(bad, 0)

    def test_rejects_bad_year_tick(self):
        for bad in (-1, TICKS_PER_YEAR, TICKS_PER_YEAR + 1200):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    absolute_tick(128, bad)

    def test_rejects_non_int_halves(self):
        # Bools are ints to isinstance — True must not read as 1.
        for year, tick in ((True, 0), (128, True), ("128", 0),
                           (128, "0"), (None, 0), (128, None),
                           (128.0, 0), (128, 0.0)):
            with self.subTest(year=year, tick=tick):
                with self.assertRaises(TypeError):
                    absolute_tick(year, tick)  # type: ignore[arg-type]


class TestParseClock(unittest.TestCase):
    """Malformed-input table: the status dict is Lua JSON, so any
    half may be missing, mistyped, or out of range. The parser
    returns None on all of it — never raises, never invents a
    clock (a bad clock must never trigger a timeline clear)."""

    def test_valid_status(self):
        self.assertEqual(parse_clock({"year": 128, "year_tick": 0}),
                         (128, 0))
        self.assertEqual(
            parse_clock({"year": 125, "year_tick": 72000,
                         "date": "125-06-02"}),
            (125, 72000))

    def test_malformed_statuses_return_none(self):
        bad = [
            None, "128-02-13", [], 128, True,
            {}, {"year": 128}, {"year_tick": 0},
            {"year": "128", "year_tick": 0},
            {"year": 128, "year_tick": "0"},
            {"year": None, "year_tick": 0},
            {"year": 128, "year_tick": None},
            {"year": True, "year_tick": 0},
            {"year": 128, "year_tick": True},
            {"year": 128.0, "year_tick": 0},
            {"year": 128, "year_tick": 0.0},
            {"year": 0, "year_tick": 0},
            {"year": -5, "year_tick": 0},
            {"year": 128, "year_tick": -1},
            {"year": 128, "year_tick": TICKS_PER_YEAR},
            {"year": 128, "year_tick": TICKS_PER_YEAR + 1},
        ]
        for status in bad:
            with self.subTest(status=status):
                self.assertIsNone(parse_clock(status))

    def test_absolute_from_status(self):
        self.assertEqual(
            absolute_tick_from_status({"year": 128, "year_tick": 5}),
            _abs(128, 5))
        self.assertIsNone(absolute_tick_from_status({"year": 128}))
        self.assertIsNone(absolute_tick_from_status(None))
        self.assertIsNone(absolute_tick_from_status("nope"))


class TestAbsoluteTickFromState(unittest.TestCase):
    """Malformed-input table for the full state dict."""

    def test_valid_state(self):
        state = {"status": {"year": 128, "year_tick": 1200,
                            "date": "128-01-02"},
                 "stocks": {}}
        self.assertEqual(absolute_tick_from_state(state), _abs(128, 1200))

    def test_malformed_states_return_none(self):
        bad = [
            None, "state", [], 42, True, {},
            {"status": None}, {"status": "x"}, {"status": []},
            {"status": {}}, {"status": {"year": 128}},
            {"status": {"year_tick": 0}},
            {"status": {"year": 0, "year_tick": 0}},
            {"status": {"year": 128, "year_tick": 403200}},
            {"status": {"year": True, "year_tick": 0}},
        ]
        for state in bad:
            with self.subTest(state=state):
                self.assertIsNone(absolute_tick_from_state(state))


class TestIsReload(unittest.TestCase):
    def test_never_sampled_is_not_a_reload(self):
        self.assertFalse(is_reload(None, _abs(128, 0)))

    def test_year_boundary_is_not_a_reload(self):
        self.assertFalse(is_reload(_abs(127, 403199), _abs(128, 0)))

    def test_same_year_forward_is_not_a_reload(self):
        self.assertFalse(is_reload(_abs(128, 1000), _abs(128, 2000)))

    def test_same_tick_is_not_a_reload(self):
        self.assertFalse(is_reload(_abs(128, 5000), _abs(128, 5000)))

    def test_same_year_backwards_is_a_reload(self):
        self.assertTrue(is_reload(_abs(128, 200 * 1200),
                                  _abs(128, 85 * 1200)))

    def test_earlier_year_is_a_reload(self):
        self.assertTrue(is_reload(_abs(128, 1000), _abs(127, 400000)))

    def test_back_by_one_tick_is_a_reload(self):
        self.assertTrue(is_reload(_abs(128, 5000), _abs(128, 4999)))

    def test_rejects_bad_inputs(self):
        with self.assertRaises(TypeError):
            is_reload(True, _abs(128, 0))
        with self.assertRaises(TypeError):
            is_reload(_abs(128, 0), "x")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            is_reload(-1, _abs(128, 0))
        with self.assertRaises(ValueError):
            is_reload(_abs(128, 0), -1)


class TestSampleDecision(unittest.TestCase):
    def test_first_sample_ever(self):
        self.assertEqual(sample_decision(None, _abs(125, 0)), "sample")

    def test_year_boundary_advance_samples(self):
        # The LP-14 case: the last sample of year 127, then the
        # first tick of year 128. Old code read 0 < 403199 and
        # wiped the timeline; the decision must be "sample".
        self.assertEqual(sample_decision(_abs(127, 403199),
                                         _abs(128, 0)),
                         "sample")

    def test_same_year_forward_samples(self):
        self.assertEqual(sample_decision(_abs(128, 72000),
                                         _abs(128, 73200)),
                         "sample")

    def test_same_absolute_day_skips(self):
        # Same tick twice, and later the same day: one sample/day.
        self.assertEqual(sample_decision(_abs(128, 1200),
                                         _abs(128, 1200)),
                         "skip")
        self.assertEqual(sample_decision(_abs(128, 1200),
                                         _abs(128, 2399)),
                         "skip")

    def test_next_absolute_day_samples(self):
        self.assertEqual(sample_decision(_abs(128, 1200),
                                         _abs(128, 2400)),
                         "sample")

    def test_day_gate_across_the_boundary(self):
        # The gate's own wrap bug: with year_tick-only days the
        # last sampled day is 335 and the new day is 0, so
        # 335 >= 0 would skip sampling forever. On absolute days
        # the boundary is a new day (sample), the rest of that
        # day skips, and the next day samples again.
        self.assertEqual(sample_decision(_abs(127, 403199),
                                         _abs(128, 0)),
                         "sample")
        self.assertEqual(sample_decision(_abs(128, 0),
                                         _abs(128, 1199)),
                         "skip")
        self.assertEqual(sample_decision(_abs(128, 0),
                                         _abs(128, 1200)),
                         "sample")

    def test_genuine_reload_same_year_clears(self):
        self.assertEqual(sample_decision(_abs(128, 200 * 1200),
                                         _abs(128, 85 * 1200)),
                         "reload")

    def test_genuine_reload_earlier_year_clears(self):
        self.assertEqual(sample_decision(_abs(128, 1000),
                                         _abs(127, 400000)),
                         "reload")

    def test_reload_beats_the_day_gate(self):
        # A backwards clock also goes back a day; the decision
        # must be "reload" (clear), not "skip" (which would leave
        # the dead timeline in place and freeze sampling).
        self.assertEqual(sample_decision(_abs(128, 5000),
                                         _abs(128, 4999)),
                         "reload")


class TestDayIndex(unittest.TestCase):
    def test_monotonic_across_the_boundary(self):
        # Last day of year 127 is absolute day N; the first tick
        # of year 128 is day N+1 — no wrap, no repeat.
        self.assertEqual(day_index(_abs(128, 0)),
                         day_index(_abs(127, 403199)) + 1)
        self.assertEqual(day_index(_abs(127, 403199)), 127 * 336 + 335)
        self.assertEqual(day_index(_abs(128, 0)), 128 * 336)

    def test_rejects_bad_inputs(self):
        with self.assertRaises(TypeError):
            day_index(True)
        with self.assertRaises(ValueError):
            day_index(-1)
        with self.assertRaises(TypeError):
            year_tick_of("x")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            year_of(-403200)


if __name__ == "__main__":
    unittest.main()
