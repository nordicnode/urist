"""Unit tests for the spectator dashboard (phase 1).

render_spectator_html + collect_spectator_data + the daemon's
per-tick refresh. Route tests live in tests/test_server.py, which
owns the in-process HTTP server. No game needed.

Fixture rule (Mikey 2026-12-01): values encoding a game-returned
value are grounded in live-observed ones — the live S1 snapshot
at tick 129888 (coordinator log, 2026-12-03 ~04:19 UTC):
drink 30, food 99, wood 1069, stone 2, 2 citizens, year 1053;
Rigòth Etesdeduk, expedition leader, highly stressed, thirsty,
at (95, 96, z55). The second citizen is the live fort's manager
(the log names the role, not the dwarf), so it carries the role
and no invented name. Test ids (1, 2) are scaffolding, not game
values.
"""

import json
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.daemon import Daemon, DaemonConfig  # noqa: E402
from dfagent_harness.dwarves import record_citizens  # noqa: E402
from dfagent_harness.planner import Decision  # noqa: E402
from dfagent_harness.spectator import (  # noqa: E402
    collect_spectator_data,
    render_spectator_html,
    spectator_html_path,
)

# Live S1 snapshot, tick 129888 (see module docstring).
LIVE_TICK = 129888
LIVE_YEAR = 1053
LIVE_STOCKS = {"drink_units": 30, "food_units": 99,
               "wood_units": 1069, "stone_units": 2}


def _rigoth():
    """Rigòth Etesdeduk as the live snapshot saw him: expedition
    leader, highly stressed (category 1), thirsty, at
    (95, 96, z55)."""
    return {
        "id": 1, "name": "Rigòth Etesdeduk",
        "profession": "Expedition Leader",
        "pos": [95, 96, 55], "job": {"type": "Idle"},
        "counters": {"hunger": 10000, "thirst": 90000,
                     "sleepiness": 10000},
        "stress": {"level": 60000, "category": 1},
        "wounds": [], "mood": -1, "mood_name": "none",
        "needs": [{"need": "DrinkAlcohol", "focus": -50,
                   "level": 1}],
        "relations": [], "social": [], "traits": [],
        "emotions": [{"type": "ANNOYANCE", "thought": "Rain",
                      "strength": 10, "severity": 1}],
        "goal": {}, "skills": [],
    }


def _manager():
    """The second live citizen: the manager (role observed, name
    not recorded in the log — left blank, never invented)."""
    return {
        "id": 2, "name": "", "profession": "Manager",
        "pos": [90, 90, 55], "job": {"type": "Idle"},
        "counters": {"hunger": 0, "thirst": 0, "sleepiness": 0},
        "stress": {"level": 0, "category": 3},
        "wounds": [], "mood": -1, "mood_name": "none",
        "needs": [], "relations": [], "social": [],
        "traits": [], "emotions": [], "goal": {},
        "skills": [],
    }


def _state():
    """A tick state in the shape the daemon passes the refresh:
    status + stocks + lite units, from the live snapshot."""
    return {
        "status": {"fort_name": "Testfort", "paused": True,
                   "year": LIVE_YEAR, "year_tick": LIVE_TICK,
                   "population": {"animals": 0}},
        "stocks": dict(LIVE_STOCKS),
        "units": {"citizens": [_rigoth(), _manager()],
                  "hostiles": [], "ghosts": []},
        "buildings": {}, "jobs": {}, "items": {},
    }


def _data(**overrides):
    """Render input: the live fort header, one attention item,
    two events, the two citizens (detail from a real
    dwarf_record of the seeded sample in the collect tests;
    here plain lite rows)."""
    data = {
        "status": {
            "paused": True, "year": LIVE_YEAR, "tick": LIVE_TICK,
            "citizens": 2, "hostiles": [],
            "drink": 30, "food": 99, "wood": 1069, "stone": 2,
        },
        "attention": [{"text": "drink is low (30 units)"}],
        "events": [
            {"type": "job_completed", "severity": "info",
             "tick": LIVE_TICK, "text": "job: BrewDrink"},
            {"type": "death", "severity": "urgent",
             "tick": LIVE_TICK - 10, "text": "dwarf: Minkot"},
        ],
        "citizens": [
            {"id": 1, "name": "Rigòth Etesdeduk",
             "profession": "Expedition Leader", "job": "Idle",
             "stress_words": "highly stressed", "wound_count": 0,
             "pos": [95, 96, 55],
             "description": "Rigòth Etesdeduk, a citizen dwarf "
                            "(expedition leader)",
             "detail": {
                 "unit_id": 1, "name": "Rigòth Etesdeduk",
                 "profession": "Expedition Leader", "mood": "none",
                 "stress": {"level": 60000, "category": 1,
                            "words": "highly stressed"},
                 "needs": [{"need": "drink alcohol",
                            "focus": -50}],
                 "wounds": 0, "job": "Idle", "relations": [],
                 "social": [],
                 "traits": [{"facet": "love propensity",
                             "value": 90, "words": "very high"}],
                 "emotions": [{"type": "annoyance",
                               "thought": "rain"}],
                 "goal": "", "skills": [], "changes": [],
                 "significance": 0},
             "detail_tick": LIVE_TICK - 1200,
             "wounds": [{"part": "left arm", "severity": "minor"}]},
            {"id": 2, "name": "", "profession": "Manager",
             "job": "Idle", "stress_words": "content",
             "wound_count": 0, "pos": [90, 90, 55],
             "description": "", "detail": None,
             "detail_tick": None, "wounds": []},
        ],
    }
    data.update(overrides)
    return data


class TestSpectatorRender(unittest.TestCase):
    def _html(self, tmp, **overrides):
        path = render_spectator_html(
            _data(**overrides), spectator_html_path(tmp),
            fort_name="Testfort")
        return path.read_text()

    def test_four_tabs_and_decisions_is_the_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = self._html(tmp)
            # Four tabs: Fort, Decisions, Events, Dwarfs — and no
            # diary tab (diary writing is OFF).
            for tab in ('data-tab="decisions"',
                        'data-tab="events"',
                        'data-tab="dwarfs"', 'data-tab="fort"'):
                self.assertIn(tab, text)
            self.assertNotIn('data-tab="diary"', text)
            # The Decisions tab IS decisions.html (one surface,
            # not a second list): an iframe, no reimplemented rows.
            self.assertIn('<iframe src="decisions.html"', text)
            self.assertIn('href="decisions.html"', text)

    def test_read_only_no_live_calls(self):
        # Defence in depth: the page must never call the daemon.
        # No fetch, no EventSource, no POST, no snapshot (T2d),
        # no token anywhere.
        with tempfile.TemporaryDirectory() as tmp:
            text = self._html(tmp)
            for token in ("fetch(", "EventSource", "XMLHttpRequest",
                          "/v1/snapshot", "/v1/unit/", "Bearer",
                          "POST", "token"):
                self.assertNotIn(token, text)

    def test_fort_header_and_attention(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = self._html(tmp)
            m = re.search(r"var DATA = (\{.*?\});\n", text, re.S)
            self.assertIsNotNone(m)
            data = json.loads(m.group(1))
            self.assertEqual(data["status"]["drink"], 30)
            self.assertEqual(data["status"]["food"], 99)
            self.assertEqual(data["status"]["wood"], 1069)
            self.assertEqual(data["status"]["stone"], 2)
            self.assertEqual(data["status"]["citizens"], 2)
            self.assertEqual(data["attention"][0]["text"],
                             "drink is low (30 units)")
            # Freshness stamp + refresh-to-update line.
            self.assertIn("through tick 129888", text)
            self.assertIn("1053-04-25", text)
            self.assertIn("refresh to update", text)

    def test_events_embedded_newest_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = self._html(tmp)
            m = re.search(r"var DATA = (\{.*?\});\n", text, re.S)
            data = json.loads(m.group(1))
            self.assertEqual(
                [e["type"] for e in data["events"]],
                ["job_completed", "death"])
            self.assertIn("job: BrewDrink", text)
            self.assertIn("dwarf: Minkot", text)
            # Kind filter is client-side.
            self.assertIn('id="event-kinds"', text)

    def test_dwarfs_list_and_detail_vintage(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = self._html(tmp)
            m = re.search(r"var DATA = (\{.*?\});\n", text, re.S)
            data = json.loads(m.group(1))
            names = [c["name"] for c in data["citizens"]]
            self.assertIn("Rigòth Etesdeduk", names)
            rigoth = data["citizens"][0]
            self.assertEqual(rigoth["stress_words"],
                             "highly stressed")
            # Detail carries the sample tick and the page labels
            # it as up to a day old, never as now.
            self.assertEqual(rigoth["detail_tick"],
                             LIVE_TICK - 1200)
            self.assertIn("up to a day old", text)
            self.assertIn("left arm", text)
            # The manager has no sample: detail None, and the page
            # says so instead of inventing one.
            self.assertIsNone(data["citizens"][1]["detail"])
            self.assertIn("No daily sample yet", text)

    def test_empty_states(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = self._html(
                tmp, status=None, attention=[], events=[],
                citizens=[])
            self.assertIn("No fort status yet", text)
            self.assertIn("No citizens in the fort.", text)
            self.assertIn("no ticks yet", text)

    def test_script_breakout_escaped(self):
        # diary.py:3773 — a value containing </script> must not
        # break out of the embedded JSON.
        with tempfile.TemporaryDirectory() as tmp:
            text = self._html(
                tmp, events=[{"type": "report", "severity": "info",
                              "tick": 1,
                              "text": "x </script><script>"}])
            # Exactly one literal </script>: the page's own closer.
            self.assertEqual(text.count("</script>"), 1)
            self.assertIn("<\\/script>", text)


class TestSpectatorCollect(unittest.TestCase):
    def _daemon(self, tmp):
        return Daemon(config=DaemonConfig(), state_dir=Path(tmp))

    def test_collect_from_live_shaped_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                # One journalled decision + one bus event, so the
                # refresh change key moves; one daily sample per
                # citizen, so the detail has a real source.
                daemon.journal.log_decision(
                    Decision(1, "needs", "brew drink now",
                             "drink 30u", "queue_job", {}, "drink:brew"),
                    tick=LIVE_TICK, year=LIVE_YEAR, ok=True,
                    status="executed",
                    fallback_reason="decider_rule")
                daemon.journal.log_event(
                    "job_completed", "BrewDrink finished",
                    tick=LIVE_TICK)
                record_citizens(daemon.store, LIVE_TICK - 1200,
                                [_rigoth(), _manager()])
                daemon._recent_events.append({
                    "seq": 7, "id": 7, "type": "job_completed",
                    "severity": "info", "tick": LIVE_TICK,
                    "year": LIVE_YEAR, "at": 1796270000,
                    "source": "poll",
                    "data": {"job": "BrewDrink"}})
                data = collect_spectator_data(daemon, _state())
                self.assertEqual(data["status"]["drink"], 30)
                self.assertEqual(data["status"]["food"], 99)
                self.assertEqual(data["status"]["citizens"], 2)
                self.assertEqual(data["status"]["tick"], LIVE_TICK)
                self.assertEqual(len(data["events"]), 1)
                self.assertEqual(data["events"][0]["type"],
                                 "job_completed")
                self.assertEqual(data["events"][0]["text"],
                                 "job: BrewDrink")
                self.assertEqual(len(data["citizens"]), 2)
                rigoth = data["citizens"][0]
                self.assertEqual(rigoth["name"],
                                 "Rigòth Etesdeduk")
                self.assertEqual(rigoth["stress_words"],
                                 "highly stressed")
                self.assertIsNotNone(rigoth["detail"])
                self.assertEqual(rigoth["detail"]["name"],
                                 "Rigòth Etesdeduk")
                self.assertEqual(rigoth["detail_tick"],
                                 LIVE_TICK - 1200)
                # The unmet need survives into the detail.
                self.assertEqual(
                    rigoth["detail"]["needs"][0]["need"],
                    "drink alcohol")
            finally:
                daemon.journal.close()
                daemon.store.close()

    def test_collect_falls_back_to_journal_events(self):
        # No bus window yet: the durable daemon_events feed the
        # Events tab instead of an empty list.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                daemon.journal.log_event(
                    "death", "Minkot died", tick=LIVE_TICK)
                data = collect_spectator_data(daemon, _state())
                self.assertEqual(len(data["events"]), 1)
                self.assertEqual(data["events"][0]["type"], "death")
                self.assertEqual(data["events"][0]["text"],
                                 "Minkot died")
            finally:
                daemon.journal.close()
                daemon.store.close()

    def test_collect_never_raises(self):
        # A daemon with no poller, no bus window and a broken
        # journal degrades to empty sections, never a raise.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.journal.close()
            daemon.journal._db = None  # type: ignore[assignment]
            daemon._recent_events = None  # type: ignore[assignment]
            data = collect_spectator_data(daemon, _state())
            self.assertEqual(data["status"]["drink"], 30)
            self.assertEqual(data["events"], [])
            daemon.store.close()


class TestDaemonSpectatorRefresh(unittest.TestCase):
    def _daemon(self, tmp):
        return Daemon(config=DaemonConfig(), state_dir=Path(tmp))

    def test_refresh_writes_once_then_skips(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                daemon.journal.log_decision(
                    Decision(1, "needs", "brew drink now",
                             "drink 30u", "queue_job", {}, "drink:brew"),
                    tick=LIVE_TICK, year=LIVE_YEAR, ok=True,
                    status="executed",
                    fallback_reason="decider_rule")
                state = _state()
                html_path = spectator_html_path(tmp)
                self.assertFalse(html_path.exists())
                daemon._refresh_spectator_html(state)
                self.assertTrue(html_path.exists())
                text = html_path.read_text()
                # Names ride in the embedded JSON (non-ASCII is
                # \u-escaped there), so parse it, like the render
                # tests do.
                m = re.search(r"var DATA = (\{.*?\});\n", text, re.S)
                self.assertIsNotNone(m)
                data = json.loads(m.group(1))
                self.assertEqual(data["citizens"][0]["name"],
                                 "Rigòth Etesdeduk")
                self.assertEqual(data["status"]["drink"], 30)
                mtime = html_path.stat().st_mtime_ns
                time.sleep(0.01)
                daemon._refresh_spectator_html(state)
                self.assertEqual(html_path.stat().st_mtime_ns, mtime)
                # A new bus event lands: the next refresh rewrites.
                daemon._recent_events.append({
                    "seq": 8, "id": 8, "type": "death",
                    "severity": "urgent", "tick": LIVE_TICK,
                    "year": LIVE_YEAR, "at": 1796270001,
                    "source": "poll", "data": {}})
                time.sleep(0.01)
                daemon._refresh_spectator_html(state)
                self.assertGreater(html_path.stat().st_mtime_ns,
                                   mtime)
                self.assertIn('"type": "death"',
                              html_path.read_text())
            finally:
                daemon.journal.close()
                daemon.store.close()

    def test_refresh_never_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.journal.close()
            daemon.journal._db = None  # type: ignore[assignment]
            daemon._refresh_spectator_html({"status": {}})
            daemon.store.close()


if __name__ == "__main__":
    unittest.main()
