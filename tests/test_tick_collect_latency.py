"""Tick-collect-latency: section/phase timing, poller collect
suppression during a planner tick, and the Lua source cache.

Offline only: fake clients, no game. The live A/B (tick wall time
before/after on the fort) is the coordinator's, per
proof/tick-collect-latency/PROOF.md.
"""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import events as ev  # noqa: E402
from dfagent_harness.lua_source import load_lua_text  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _fixture():
    return json.loads((FIXTURES / "observe-athelunol.json").read_text())


class _FakeClient:
    """Canned per-section payloads (the test_observe shape)."""

    def __init__(self, fixture):
        self.fixture = fixture
        self.lua_calls = []

    def reset(self):
        pass

    def get_version(self):
        return dict(self.fixture["meta"]["version"])

    def run_lua_json(self, code, timeout=None):
        self.lua_calls.append(code)
        if "df.global.ui.caravans" in code:
            return []
        from dfagent_harness.observe import SECTIONS
        for section in SECTIONS:
            if f"section = '{section}'" in code:
                if section in ("stocks", "items"):
                    return {"ok": True, "section": "stocks",
                            "stocks": self.fixture["stocks"],
                            "items": self.fixture["items"]}
                return {"ok": True, "section": section,
                        section: self.fixture[section]}
        raise AssertionError("fake client could not identify helper")


class TestCollectSectionTiming(unittest.TestCase):
    def test_section_ms_keyed_by_lua_file_counted_once(self):
        client = _FakeClient(_fixture())
        state = collect(client, sections=("stocks", "items", "units"))
        section_ms = state["meta"]["section_ms"]
        # stocks.lua serves both sections in one call: one entry.
        self.assertEqual(sorted(section_ms),
                         ["stocks.lua", "units.lua"])
        for ms in section_ms.values():
            self.assertIsInstance(ms, int)
            self.assertGreaterEqual(ms, 0)
        self.assertEqual(len(client.lua_calls), 2)
        # Snapshot content unchanged by the timing meta.
        self.assertIn("stocks", state)
        self.assertIn("items", state)
        self.assertIn("units", state)

    def test_failed_section_still_timed(self):
        class Failing(_FakeClient):
            def run_lua_json(self, code, timeout=None):
                if "section = 'units'" in code:
                    return {"ok": False, "section": "units",
                            "error": "kaboom"}
                return super().run_lua_json(code, timeout)

        state = collect(Failing(_fixture()),
                        sections=("units", "status"))
        self.assertIn("units.lua", state["meta"]["section_ms"])
        self.assertEqual(state["errors"],
                         [{"section": "units", "error": "kaboom "
                          "(survival retry at 90s also "
                          "failed: kaboom)"}])


class TestLuaSourceCache(unittest.TestCase):
    def test_byte_identical_and_edit_picked_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "helper.lua"
            path.write_text("return 1\n")
            self.assertEqual(load_lua_text(path), "return 1\n")
            self.assertEqual(load_lua_text(path), "return 1\n")
            # An edit (new size + mtime) is picked up next call —
            # no daemon restart to iterate on Lua.
            path.write_text("return 22\n")
            later = time.time() + 2
            os.utime(path, (later, later))
            self.assertEqual(load_lua_text(path), "return 22\n")

    def test_missing_file_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(OSError):
                load_lua_text(Path(tmp) / "nope.lua")


class _FakeObserve:
    def __init__(self):
        self.collects = 0

    def collect(self, client, sections=(), lite_units=False):
        self.collects += 1
        return {"status": {"paused": True, "year_tick": 100,
                           "save_dir": "region1"},
                "units": {"citizens": [], "hostiles": []},
                "jobs": {"list": []}, "reports": {},
                "justice": {}, "errors": []}


class TestPollerSuppression(unittest.TestCase):
    def _poller(self):
        return ev.EventPoller(client=mock.Mock(), bus=ev.EventBus())

    def _poll(self, poller, fake_observe, force=False, paused=True):
        with mock.patch(
                "dfagent_harness.ui.get_focus",
                return_value={"ok": True,
                              "focus": "dwarfmode/Default"}), \
                mock.patch("dfagent_harness.actions.get_paused",
                           return_value=paused):
            return poller._poll_once_locked(fake_observe,
                                            force=force)

    def test_one_collect_per_suppression_episode(self):
        poller = self._poller()
        fake = _FakeObserve()
        poller.set_collect_suppressed(True)
        self._poll(poller, fake)
        self._poll(poller, fake)
        self._poll(poller, fake)
        # One detector sample for the whole tick, not one per
        # paused_interval through a minutes-long paused tick.
        self.assertEqual(fake.collects, 1)
        # Explicit samples always collect.
        self._poll(poller, fake, force=True)
        self.assertEqual(fake.collects, 2)
        # Suppression off: normal cadence resumes.
        poller.set_collect_suppressed(False)
        self._poll(poller, fake)
        self._poll(poller, fake)
        self.assertEqual(fake.collects, 4)
        # A new episode re-arms the one-collect allowance.
        poller.set_collect_suppressed(True)
        self._poll(poller, fake)
        self._poll(poller, fake)
        self.assertEqual(fake.collects, 5)

    def test_running_game_does_not_spend_allowance(self):
        poller = self._poller()
        fake = _FakeObserve()
        poller.set_collect_suppressed(True)
        # Action burst: game running, poll is drain-only and the
        # allowance survives for the next paused poll.
        self._poll(poller, fake, paused=False)
        self.assertEqual(fake.collects, 0)
        self._poll(poller, fake, paused=True)
        self.assertEqual(fake.collects, 1)
        self._poll(poller, fake, paused=True)
        self.assertEqual(fake.collects, 1)

    def test_unsuppressed_unchanged(self):
        poller = self._poller()
        fake = _FakeObserve()
        self._poll(poller, fake)
        self._poll(poller, fake)
        self.assertEqual(fake.collects, 2)


class TestDaemonTimingJournal(unittest.TestCase):
    def _daemon(self, tmp):
        from dfagent_harness.daemon import Daemon, DaemonConfig
        return Daemon(config=DaemonConfig(), state_dir=Path(tmp))

    def test_collect_and_tick_timing_journaled(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                daemon._journal_collect_timing({
                    "meta": {"took_ms": 1234,
                             "section_ms": {"stocks.lua": 900,
                                            "units.lua": 300}},
                    "errors": [{"section": "jobs",
                                "error": "x"}]})
                daemon._journal_tick_timing(
                    {"collect_ms": 1000, "planner_ms": 2000},
                    3500)
                rows = daemon.journal.recent_events(limit=10) \
                    if hasattr(daemon.journal, "recent_events") \
                    else None
                if rows is None:
                    # Fall back to the journal DB directly.
                    import sqlite3
                    con = sqlite3.connect(
                        Path(tmp) / "journal.db")
                    rows = [{"kind": k, "detail": d} for k, d in
                            con.execute(
                                "SELECT kind, detail FROM "
                                "daemon_events ORDER BY id")]
                    con.close()
                kinds = {r["kind"]: r["detail"] for r in rows}
                collect_detail = json.loads(kinds["collect_timing"])
                self.assertEqual(collect_detail["section_ms"]
                                 ["stocks.lua"], 900)
                self.assertEqual(collect_detail["errors"], ["jobs"])
                tick_detail = json.loads(kinds["tick_timing"])
                self.assertEqual(tick_detail["total_ms"], 3500)
                self.assertEqual(tick_detail["planner_ms"], 2000)
            finally:
                daemon.journal.close()
                daemon.store.close()

    def test_malformed_timing_journals_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                daemon._journal_collect_timing(None)
                daemon._journal_collect_timing({"meta": "nope"})
                daemon._journal_collect_timing(
                    {"meta": {"section_ms": {"x": "bad"}}})
                daemon._journal_tick_timing(None, 1)
                daemon._journal_tick_timing({}, 1)
                import sqlite3
                con = sqlite3.connect(Path(tmp) / "journal.db")
                n = con.execute(
                    "SELECT COUNT(*) FROM daemon_events WHERE "
                    "kind IN ('collect_timing', 'tick_timing')"
                ).fetchone()[0]
                con.close()
                self.assertEqual(n, 0)
            finally:
                daemon.journal.close()
                daemon.store.close()


if __name__ == "__main__":
    unittest.main()
