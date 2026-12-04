"""Offline tests for the acceptance target flags
(eval-acceptance-live-url).

The runner must target the live S2 daemon by default (8766) and
accept an explicit target via --daemon-url / --state-dir, so a
health check (and the events/journal reads) can be pointed at a
scratch daemon without touching live. Tested by loading
scripts/acceptance_run.py directly, the same pattern as
test_m1_driver_target.py. No game, no network, no DFHack RPC:
main() is only exercised as far as the health gate.
"""

import importlib.util
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_SPEC = importlib.util.spec_from_file_location(
    "acceptance_run",
    Path(__file__).resolve().parent.parent
    / "scripts" / "acceptance_run.py")
acceptance_run = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(acceptance_run)

LIVE_URL = "http://127.0.0.1:8766"
SCRATCH_URL = "http://127.0.0.1:8770"


def _resp(payload):
    m = mock.Mock()
    m.read.return_value = json.dumps(payload).encode()
    m.__enter__ = mock.Mock(return_value=m)
    m.__exit__ = mock.Mock(return_value=False)
    return m


class TestLiveDefault(unittest.TestCase):
    def test_bare_default_is_the_live_s2_daemon(self):
        self.assertEqual(acceptance_run.DAEMON_URL, LIVE_URL)


class TestDaemonHealthy(unittest.TestCase):
    def test_flagged_url_is_polled(self):
        seen = []

        def _open(url, timeout=None):
            seen.append(url)
            return _resp({"ok": True})

        with mock.patch.object(acceptance_run.urllib.request,
                               "urlopen", side_effect=_open):
            self.assertTrue(
                acceptance_run.daemon_healthy(SCRATCH_URL))
        self.assertEqual(seen, [SCRATCH_URL + "/v1/health"])

    def test_default_is_live(self):
        seen = []

        def _open(url, timeout=None):
            seen.append(url)
            return _resp({"ok": True})

        with mock.patch.object(acceptance_run.urllib.request,
                               "urlopen", side_effect=_open):
            self.assertTrue(acceptance_run.daemon_healthy())
        self.assertEqual(seen, [LIVE_URL + "/v1/health"])

    def test_unreachable_is_false(self):
        with mock.patch.object(acceptance_run.urllib.request,
                               "urlopen",
                               side_effect=Exception("down")):
            self.assertFalse(
                acceptance_run.daemon_healthy(SCRATCH_URL))


class TestStateDirThreading(unittest.TestCase):
    def test_window_events_reads_the_given_state_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            (state_dir / "events.jsonl").write_text(
                json.dumps({"tick": 150, "type": "unit_death",
                            "data": {}}) + "\n"
                + json.dumps({"tick": 999, "type": "unit_death",
                              "data": {}}) + "\n")
            out = acceptance_run.window_events(100, 200, state_dir)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["tick"], 150)

    def test_threat_tick_reads_the_given_state_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            con = sqlite3.connect(str(state_dir / "journal.db"))
            con.execute("CREATE TABLE decisions "
                        "(tick INTEGER, goal_key TEXT)")
            con.execute("INSERT INTO decisions VALUES (150, "
                        "'threat:goblin')")
            con.execute("INSERT INTO decisions VALUES (999, "
                        "'threat:goblin')")
            con.commit()
            con.close()
            tick = acceptance_run.threat_decision_tick(
                100, 200, state_dir)
        self.assertEqual(tick, 150)


class TestMainFlags(unittest.TestCase):
    def _run_main(self, argv):
        seen = {}

        def _fake_healthy(url=None):
            seen["url"] = url
            return False

        with mock.patch.object(sys, "argv",
                               ["acceptance_run.py"] + argv), \
                mock.patch.object(
                    acceptance_run, "daemon_healthy",
                    side_effect=_fake_healthy):
            return acceptance_run.main(), seen.get("url")

    def test_flagged_url_reaches_the_health_gate(self):
        rc, url = self._run_main(["--daemon-url", SCRATCH_URL])
        self.assertEqual(rc, 2)
        self.assertEqual(url, SCRATCH_URL)

    def test_bare_health_gate_uses_live(self):
        rc, url = self._run_main([])
        self.assertEqual(rc, 2)
        self.assertEqual(url, LIVE_URL)


if __name__ == "__main__":
    unittest.main()
