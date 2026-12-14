"""Advance-window + flood-cadence tests (tick-throughput).

Live shape being fixed: paused tick body 200-700 s, fixed 30 s
unpaused window advancing 0-3 game ticks/cycle (tick 369497
across decisions 597-609), jobs never completing. The window
must guarantee game ticks, watchdog a flipped pause flag, break
for modal/critical events, and journal the measured advance.
Flood scan must not rescan on every daemon restart.
"""

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import daemon as daemon_mod  # noqa: E402
from dfagent_harness.daemon import Daemon, DaemonConfig  # noqa: E402


def _make_daemon(tmp, **cfg):
    config = DaemonConfig(
        planner_interval=cfg.pop("planner_interval", 0.2),
        advance_target_ticks=cfg.pop("advance_target_ticks", 100),
        advance_max_seconds=cfg.pop("advance_max_seconds", 2.0),
        advance_poll_seconds=cfg.pop("advance_poll_seconds", 0.05),
        **cfg)
    daemon = Daemon(state_dir=Path(tmp), config=config)
    daemon.journal = mock.Mock()
    daemon.client = object()
    daemon.planner = SimpleNamespace(ticks=0)
    return daemon


class TestAdvanceWindow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.daemon = _make_daemon(self.tmp.name)
        self.t0 = time.monotonic()
        self.rate = 1000.0  # game ticks per wall second
        self.paused = False

        def fake_date(client):
            tick = int((time.monotonic() - self.t0) * self.rate)
            return (125, tick % 403200)

        self.date_patch = mock.patch(
            "dfagent_harness.announcement_popup.read_game_date",
            fake_date)
        self.paused_patch = mock.patch.object(
            daemon_mod, "get_paused", lambda c: self.paused)
        self.date_patch.start()
        self.paused_patch.start()

    def tearDown(self):
        self.date_patch.stop()
        self.paused_patch.stop()
        self.tmp.cleanup()

    def test_target_ticks_reached(self):
        stats = self.daemon._advance_window()
        self.assertEqual(stats["reason"], "target")
        self.assertGreaterEqual(stats["advanced"], 100)
        kinds = [c.args[0] for c in
                 self.daemon.journal.log_event.call_args_list]
        self.assertIn("advance_window", kinds)

    def test_fast_game_interval_does_not_bind(self):
        # game-tick-waits: interval 10 s, target 100 ticks, fast
        # fort. Waiting BOTH bounds advanced 1,017 ticks live
        # scratch 2026-12-14 (interval bound at ~100 ticks/s);
        # the target alone must end the window promptly.
        self.daemon.config.planner_interval = 10.0
        stats = self.daemon._advance_window()
        self.assertEqual(stats["reason"], "target")
        self.assertGreaterEqual(stats["advanced"], 100)
        self.assertLess(stats["advanced"], 1000)
        self.assertLess(stats["wall_s"], 5.0)
        self.assertEqual(stats["interval_s"], 10.0)

    def test_slow_game_extends_past_interval_to_cap(self):
        # 10 ticks/s: 100-tick target needs 10 s, cap is 2 s.
        # Old behaviour would stop at the 0.2 s interval with
        # ~2 ticks; the window must ride to the cap instead.
        self.rate = 10.0
        stats = self.daemon._advance_window()
        self.assertEqual(stats["reason"], "cap")
        self.assertGreaterEqual(stats["wall_s"], 1.9)
        self.assertGreater(stats["advanced"], 10)

    def test_frozen_game_journals_stalled_cap(self):
        self.rate = 0.0
        self.daemon.config.advance_max_seconds = 0.5
        with mock.patch("dfagent_harness.ui.get_focus",
                        return_value={"focus": "dwarfmode/Default",
                                      "ok": True}):
            stats = self.daemon._advance_window()
        self.assertEqual(stats["reason"], "stalled_cap")
        self.assertEqual(stats["advanced"], 0)

    def test_paused_flip_watchdog_reunpauses(self):
        # Flag flips paused shortly after window start; the
        # watchdog re-unpauses once and the window completes.
        def flipping_date(client):
            tick = int((time.monotonic() - self.t0) * self.rate)
            if tick > 20 and self.daemon._advance_window:
                self.paused = True
            return (125, tick % 403200)

        def reunpause():
            self.paused = False
            self.rate = 1000.0

        self.daemon._unpause_at_tick_end = reunpause
        with mock.patch(
                "dfagent_harness.announcement_popup.read_game_date",
                flipping_date), \
                mock.patch("dfagent_harness.ui.get_focus",
                           return_value={
                               "focus": "dwarfmode/Default",
                               "ok": True}):
            stats = self.daemon._advance_window()
        self.assertGreaterEqual(stats["reunpauses"], 1)

    def test_modal_breaks_window(self):
        self.rate = 0.0
        self.paused = True
        # Paused at start is a plain interval; modal mid-window
        # needs the flag to flip after start.
        self.paused = False

        def flipping_date(client):
            tick = int((time.monotonic() - self.t0) * 1000)
            if tick > 20:
                self.paused = True
            return (125, 1000)

        with mock.patch(
                "dfagent_harness.announcement_popup.read_game_date",
                flipping_date), \
                mock.patch("dfagent_harness.ui.get_focus",
                           return_value={
                               "focus": "textviewer/SomeReport",
                               "ok": True}):
            stats = self.daemon._advance_window()
        self.assertEqual(stats["reason"], "modal")

    def test_critical_event_breaks_window(self):
        self.rate = 10.0

        def event_date(client):
            tick = int((time.monotonic() - self.t0) * self.rate)
            if tick > 5 and not self.daemon._recent_events:
                self.daemon._recent_events.append(
                    {"type": "invasion", "severity": "critical"})
            return (125, tick % 403200)

        with mock.patch(
                "dfagent_harness.announcement_popup.read_game_date",
                event_date):
            stats = self.daemon._advance_window()
        self.assertEqual(stats["reason"], "critical_event")

    def test_loop_paused_plain_interval(self):
        self.daemon._loop_paused = True
        stats = self.daemon._advance_window()
        self.assertEqual(stats["reason"], "interval")
        self.assertIsNone(stats["advanced"])

    def test_paused_at_start_plain_interval(self):
        self.paused = True
        stats = self.daemon._advance_window()
        self.assertEqual(stats["reason"], "paused_at_start")

    def test_unreadable_clock_plain_interval(self):
        with mock.patch(
                "dfagent_harness.announcement_popup.read_game_date",
                return_value=None):
            stats = self.daemon._advance_window()
        self.assertEqual(stats["reason"], "unreadable")


class TestAdvanceConfig(unittest.TestCase):
    def test_defaults(self):
        cfg = DaemonConfig()
        self.assertEqual(cfg.advance_target_ticks, 1200)
        self.assertEqual(cfg.advance_max_seconds, 240.0)
        self.assertEqual(cfg.advance_poll_seconds, 0.5)

    def test_malformed_rejected(self):
        for bad in ({"advance_target_ticks": "1200"},
                    {"advance_target_ticks": True},
                    {"advance_target_ticks": -1},
                    {"advance_max_seconds": "240"},
                    {"advance_max_seconds": 0},
                    {"advance_poll_seconds": None}):
            with self.assertRaises(ValueError, msg=str(bad)):
                DaemonConfig(**bad)

    def test_config_round_trip(self):
        cfg = DaemonConfig.from_dict(
            {"advance_target_ticks": 600,
             "advance_max_seconds": 120.0})
        self.assertEqual(cfg.advance_target_ticks, 600)
        self.assertEqual(cfg.to_dict()["advance_max_seconds"], 120.0)


class TestFloodScanCadencePersisted(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.daemon = _make_daemon(self.tmp.name)
        self.daemon.planner = SimpleNamespace(ticks=0)
        self.daemon.client = object()

    def tearDown(self):
        self.tmp.cleanup()

    def _state(self, year_tick):
        return {"status": {"year": 125, "year_tick": year_tick},
                "buildings": {"list": []}}

    def test_restart_does_not_rescan_recent_clock(self):
        # Persisted scan at abs tick for (125, 72000); current
        # clock 100 ticks later, planner.ticks=0 (restart shape
        # that used to rescan): no scan.
        abs_tick = 125 * 403200 + 72000
        (Path(self.tmp.name) / "flood-scan.json").write_text(
            json.dumps({"abs_tick": abs_tick}))
        self.assertFalse(
            self.daemon._maybe_water_scan(self._state(72100)))

    def test_scan_due_after_game_tick_cadence(self):
        abs_tick = 125 * 403200 + 72000
        (Path(self.tmp.name) / "flood-scan.json").write_text(
            json.dumps({"abs_tick": abs_tick}))
        # Due, but no fort areas: refuses after the cadence
        # gate (journal), proving it passed cadence.
        self.assertFalse(
            self.daemon._maybe_water_scan(self._state(72000 + 12000)))
        self.daemon.journal.log_event.assert_called()

    def test_rewind_is_due(self):
        abs_tick = 125 * 403200 + 72000
        (Path(self.tmp.name) / "flood-scan.json").write_text(
            json.dumps({"abs_tick": abs_tick}))
        self.assertFalse(
            self.daemon._maybe_water_scan(self._state(1000)))
        self.daemon.journal.log_event.assert_called()

    def test_malformed_persisted_ignored(self):
        (Path(self.tmp.name) / "flood-scan.json").write_text(
            '{"abs_tick": "soon"}')
        self.assertIsNone(self.daemon._persisted_flood_scan_tick())
        (Path(self.tmp.name) / "flood-scan.json").write_text(
            "not json")
        self.assertIsNone(self.daemon._persisted_flood_scan_tick())


if __name__ == "__main__":
    unittest.main()
