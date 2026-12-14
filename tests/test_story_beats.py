"""R2-31: the observations channel is no longer distress-only.

Typed bus story beats (strange mood, caravan, invasion, crime,
punishment, mandate, flood) reach the diary feed through
day_events.story_beats; journal beats (liaison meeting, flood
detected/cleared, world announcement) reach the daily summary's
observations. Malformed payloads degrade to generic sentences.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.day_events import (  # noqa: E402
    read_day_events, story_beat_sentence)
from dfagent_harness.diary import (  # noqa: E402
    journal_beat_sentence)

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


class TestStoryBeatSentence(unittest.TestCase):
    def test_named_beats(self):
        self.assertEqual(
            story_beat_sentence("strange_mood", {
                "dwarf_name": "Olon", "mood_type": "fey"}),
            "Olon was taken by a strange mood (fey).")
        self.assertEqual(
            story_beat_sentence("caravan", {
                "caravan": {"civ_name": "Umshadònul",
                            "race": "Dwarven"}}),
            "A caravan from Umshadònul reached the depot.")
        self.assertEqual(
            story_beat_sentence("caravan_departed", {
                "caravan": {"race": "Elven"}}),
            "The caravan from Elven left.")
        self.assertEqual(
            story_beat_sentence("crime", {"text": "theft witnessed"}),
            "A crime was witnessed: theft witnessed")
        self.assertEqual(
            story_beat_sentence("mandate", {
                "mandate": {"item_name": "beds"}}),
            "A noble mandate was issued for beds.")

    def test_malformed_payloads_degrade(self):
        cases = [
            ("strange_mood", None), ("strange_mood", "x"),
            ("strange_mood", {"dwarf_name": 7, "mood_type": []}),
            ("caravan", {"caravan": "nope"}),
            ("caravan", {"caravan": {"civ_name": None}}),
            ("invasion", {"args": [1, 2]}),
            ("crime", {"text": 42}),
            ("punishment", {}),
            ("mandate", {"mandate": [1]}),
            ("mandate_expiring", None),
            ("flood", {"summary": {"x": 1}}),
        ]
        for etype, data in cases:
            out = story_beat_sentence(etype, data)
            self.assertIsInstance(out, str, (etype, data))
            self.assertTrue(out.endswith("."), (etype, out))

    def test_non_beats_are_none(self):
        for etype in ("daemon_started", "job_completed",
                      "stock_low", "dwarf_distress", "threat",
                      "season_change", None, 7, ""):
            self.assertIsNone(story_beat_sentence(etype, {}))


class TestReadDayEventsBeats(unittest.TestCase):
    def test_beats_land_deduped_and_count_as_events(self):
        path = _write([
            _event("strange_mood", DAY + 10, dwarf_name="Olon",
                   mood_type="fey"),
            _event("strange_mood", DAY + 20, dwarf_name="Olon",
                   mood_type="fey"),
            _event("caravan", DAY + 30,
                   caravan={"civ_name": "Umshadònul"}),
            _event("daemon_started", DAY + 40),
            _event("invasion", DAY + 5000),  # next day: excluded
        ])
        out = read_day_events(path, 125, DAY)
        self.assertEqual(out["story_beats"], [
            "Olon was taken by a strange mood (fey).",
            "A caravan from Umshadònul reached the depot.",
        ])
        self.assertTrue(out["has_events"])

    def test_beat_only_day_is_not_quiet(self):
        from dfagent_harness.diary import _day_is_quiet
        feed = {"events": {"story_beats": ["An invasion came "
                                           "upon the fort."],
                           "completions": []}}
        self.assertFalse(_day_is_quiet(feed))


class TestJournalBeatSentence(unittest.TestCase):
    def test_world_announcement_strips_framing(self):
        self.assertEqual(
            journal_beat_sentence(
                "world_announcement",
                "world announcement (tick 100900, year 125, "
                "time 3, source popup): The fortress has "
                "attracted no migrants this season."),
            "The fortress has attracted no migrants this season.")

    def test_liaison_drops_agreement_tail(self):
        out = journal_beat_sentence(
            "liaison_meeting",
            "liaison meeting (peek view); agreement: request "
            "beds; options: accept_plan")
        self.assertEqual(out, "liaison meeting (peek view)")

    def test_malformed_details(self):
        self.assertIsNone(journal_beat_sentence(
            "world_announcement", None))
        self.assertIsNone(journal_beat_sentence(
            "world_announcement", "no framing here"))
        self.assertEqual(
            journal_beat_sentence("liaison_meeting", None),
            "The outpost liaison met with the fort.")
        self.assertEqual(
            journal_beat_sentence("flood_detected", ""),
            "Water flooded part of the fort.")
        self.assertIsNone(journal_beat_sentence("daemon_started",
                                                "x"))


if __name__ == "__main__":
    unittest.main()


class TestBeatEchoDedup(unittest.TestCase):
    def test_mood_announcement_echo_dropped(self):
        from dfagent_harness.diary import (
            _observation_duplicated_by_beat)
        beats = ["Rakust Alnistun was taken by a strange mood "
                 "(Secretive)."]
        self.assertTrue(_observation_duplicated_by_beat(
            "Rakust Alnistun, Armorer withdraws from society...",
            beats))
        # Distress about the same dwarf is a different fact.
        self.assertFalse(_observation_duplicated_by_beat(
            "Rakust Alnistun was in distress, thirsty.", beats))
        # Another dwarf's mood announcement is not an echo.
        self.assertFalse(_observation_duplicated_by_beat(
            "Olon, Mason withdraws from society...", beats))
        self.assertFalse(_observation_duplicated_by_beat(
            None, beats))
