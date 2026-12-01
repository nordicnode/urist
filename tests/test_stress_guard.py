"""Offline tests for the LP-26 imminent-break guard
(stress_guard.py). No game needed.

Live grounding: fall 13 (2026-11-30 ~12:10 UTC) — ghost Dastot
batters Logem -> tantrum -> cancels Gather Plants -> ghost Ás
batters Logem -> "Logem has gone berserk!". The guard trips on
the cancellation / tantrum-risk edge / battering in the tick a
category-0 citizen is breaking, and stays silent otherwise.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.stress_guard import (  # noqa: E402
    BREAK_WINDOW_TICKS,
    break_imminent,
)

TICK = 158427

LOGEM = {
    "id": 5073, "name": "Logem Uzolònul", "profession": "Farmer",
    "stress": {"level": 100000, "category": 0},
    "labors": ["BREWER", "HERBALIST", "MINE", "PLANT"],
    "needs": [{"need": "CraftObject", "level": 5, "focus": -70330}],
}

CALM = dict(LOGEM, stress={"level": 20000, "category": 3})


def _cancel(text, tick=TICK):
    return {"type": "job_cancelled", "severity": "warn",
            "urgency": 1, "tick": tick, "year": 129, "at": "12:10",
            "source": "reports",
            "data": {"text": text, "pos": [91, 91, 174],
                     "announcement": "cancel"}}


def _distress(kind="tantrum_risk", tick=TICK, name="Logem Uzolònul"):
    return {"type": "dwarf_distress", "severity": "warn",
            "urgency": 1, "tick": tick, "year": 129, "at": "12:10",
            "source": "stress",
            "data": {"unit_id": 5073, "name": name, "kind": kind,
                     "detail": "stress category 0 (breaking point)"}}


def _report(text, tick=TICK):
    return {"type": "report", "severity": "info", "urgency": 0,
            "tick": tick, "year": 129, "at": "12:10",
            "source": "reports",
            "data": {"text": text, "pos": [91, 91, 174],
                     "announcement": "combat"}}


class TestTripTable(unittest.TestCase):
    def test_cancellation_trips(self):
        reason = break_imminent(
            [LOGEM],
            [_cancel("Logem Uzolònul cancels Gather Plants: "
                     "No path or no plants")],
            TICK)
        self.assertIsNotNone(reason)
        self.assertIn("cancels Gather Plants", reason)

    def test_cancellation_trips_on_unaccented_text(self):
        # The game's reports fold accents (the record reads
        # "Uzolònul", the report "Uzolonul") — the match must
        # fold both sides or the guard never trips live.
        reason = break_imminent(
            [LOGEM],
            [_cancel("Logem Uzolonul cancels Gather Plants: "
                     "No path or no plants")],
            TICK)
        self.assertIsNotNone(reason)

    def test_tantrum_risk_trips(self):
        reason = break_imminent(
            [LOGEM], [_distress()], TICK)
        self.assertIsNotNone(reason)
        self.assertIn("tantrum risk", reason)
        self.assertIn("Logem", reason)

    def test_battering_trips(self):
        reason = break_imminent(
            [LOGEM],
            [_report("Es Oslanlumash Vathezoddom, Ghostly Miner "
                     "batters Logem Uzolonul")],
            TICK)
        self.assertIsNotNone(reason)
        self.assertIn("batters", reason)

    def test_battering_another_dwarf_does_not_trip(self):
        self.assertIsNone(break_imminent(
            [LOGEM],
            [_report("Es Oslanlumash Vathezoddom, Ghostly Miner "
                     "batters Mestthos Uzolònul")],
            TICK))

    def test_cancellation_of_another_dwarf_does_not_trip(self):
        self.assertIsNone(break_imminent(
            [LOGEM],
            [_cancel("Mestthos Uzolònul cancels Gather Plants: "
                     "No path or no plants")],
            TICK))

    def test_other_distress_kind_does_not_trip(self):
        self.assertIsNone(break_imminent(
            [LOGEM], [_distress(kind="dehydrated")], TICK))

    def test_tantrum_risk_for_another_dwarf_does_not_trip(self):
        # Attributed by name only (no unit_id): another dwarf's
        # name does not trip.
        named = _distress(tick=TICK, name="Mestthos Uzolònul")
        del named["data"]["unit_id"]
        self.assertIsNone(break_imminent([LOGEM], [named], TICK))
        # Attributed by unit_id: another dwarf's id does not
        # trip, even when the name also names him.
        other = _distress(tick=TICK)
        other["data"]["unit_id"] = 9999
        other["data"]["name"] = "Mestthos Uzolònul"
        self.assertIsNone(break_imminent([LOGEM], [other], TICK))

    def test_no_trigger_event_does_not_trip(self):
        # The level alone is NOT a trip: Logem sits at category
        # 0 for the whole run — a guard that is always on is a
        # mode, not a guard.
        self.assertIsNone(break_imminent(
            [LOGEM], [_report("Logem Uzolònul drinks some water")],
            TICK))
        self.assertIsNone(break_imminent([LOGEM], [], TICK))

    def test_calm_dwarf_does_not_trip(self):
        self.assertIsNone(break_imminent(
            [CALM],
            [_cancel("Logem Uzolònul cancels Gather Plants: "
                     "No path or no plants")],
            TICK))

    def test_no_citizens_does_not_trip(self):
        self.assertIsNone(break_imminent(
            [], [_cancel("Logem Uzolònul cancels Gather Plants")],
            TICK))


class TestFreshnessWindow(unittest.TestCase):
    def test_event_at_snapshot_tick_trips(self):
        self.assertIsNotNone(break_imminent(
            [LOGEM], [_cancel("Logem Uzolònul cancels Gather "
                              "Plants", tick=TICK)], TICK))

    def test_event_a_day_old_trips(self):
        self.assertIsNotNone(break_imminent(
            [LOGEM],
            [_cancel("Logem Uzolònul cancels Gather Plants",
                     tick=TICK - BREAK_WINDOW_TICKS)],
            TICK))

    def test_event_older_than_a_day_does_not_trip(self):
        # The daemon hands decide() a rolling 200-event window:
        # without the window the same cancellation would re-trip
        # for tick after tick.
        self.assertIsNone(break_imminent(
            [LOGEM],
            [_cancel("Logem Uzolònul cancels Gather Plants",
                     tick=TICK - BREAK_WINDOW_TICKS - 1)],
            TICK))

    def test_event_after_snapshot_tick_does_not_trip(self):
        self.assertIsNone(break_imminent(
            [LOGEM],
            [_cancel("Logem Uzolònul cancels Gather Plants",
                     tick=TICK + 1)],
            TICK))

    def test_event_without_tick_never_trips(self):
        event = _cancel("Logem Uzolònul cancels Gather Plants")
        del event["tick"]
        self.assertIsNone(break_imminent([LOGEM], [event], TICK))
        event = _cancel("Logem Uzolònul cancels Gather Plants",
                        tick="158427")
        self.assertIsNone(break_imminent([LOGEM], [event], TICK))


class TestMalformedInput(unittest.TestCase):
    """The guard is advisory and must never raise out of
    decide(): every malformed shape is skipped, never counted."""

    def test_malformed_table(self):
        cases = [
            # (citizens, events, tick)
            (None, [], TICK),
            ("nope", [], TICK),
            ([LOGEM], None, TICK),
            ([LOGEM], "nope", TICK),
            ([LOGEM], [], None),
            ([LOGEM], [], "158427"),
            ([LOGEM], [], True),
            ([None, "nope", 42], [_cancel("Logem Uzolònul cancels "
                                          "Gather Plants")], TICK),
            ([{"id": 1}], [_cancel("Logem Uzolònul cancels "
                                    "Gather Plants")], TICK),
            ([{"id": 1, "stress": "nope"}],
             [_cancel("Logem Uzolònul cancels Gather Plants")], TICK),
            ([{"id": 1, "stress": {"level": "x", "category": 0}}],
             [_cancel("Logem Uzolònul cancels Gather Plants")], TICK),
            ([LOGEM], [None, "nope", 42], TICK),
            ([LOGEM], [{"type": "job_cancelled"}], TICK),
            ([LOGEM], [{"type": "job_cancelled", "tick": TICK,
                        "data": "nope"}], TICK),
            ([LOGEM], [{"type": "job_cancelled", "tick": TICK,
                        "data": {"text": 42}}], TICK),
            ([LOGEM], [{"type": "report", "tick": TICK,
                        "data": {"text": 42}}], TICK),
        ]
        for citizens, events, tick in cases:
            with self.subTest(citizens=citizens, events=events,
                              tick=tick):
                self.assertIsNone(break_imminent(citizens, events,
                                                 tick))

    def test_tantrum_risk_without_name_still_trips(self):
        # The distress event carries the unit_id, not the name,
        # in the minimal shape — the kind alone is the signal.
        event = {"type": "dwarf_distress", "tick": TICK,
                 "data": {"unit_id": 5073, "kind": "tantrum_risk"}}
        reason = break_imminent([LOGEM], [event], TICK)
        self.assertIsNotNone(reason)
        self.assertIn("tantrum risk", reason)

    def test_unnamed_breaking_citizen_still_trips_on_cancel(self):
        # No name to match against: the cancellation still trips
        # (with a sole citizen it is necessarily his) and the
        # reason quotes the text so the reader can see who
        # cancelled.
        unnamed = {"id": 5073,
                   "stress": {"level": 100000, "category": 0}}
        reason = break_imminent(
            [unnamed],
            [_cancel("Logem Uzolònul cancels Gather Plants")],
            TICK)
        self.assertIsNotNone(reason)

    def test_unnamed_breaking_citizen_never_trips_on_batters(self):
        # Without a name the batters victim cannot be attributed
        # to the breaking dwarf — a ghost battering a calm dwarf
        # is not a break signal for him.
        unnamed = {"id": 5073,
                   "stress": {"level": 100000, "category": 0}}
        self.assertIsNone(break_imminent(
            [unnamed],
            [_report("Es Oslanlumash Vathezoddom, Ghostly Miner "
                     "batters Logem Uzolonul")],
            TICK))


if __name__ == "__main__":
    unittest.main()
