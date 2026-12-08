"""Offline tests for RA-3: a transport failure during
_advance_clock ends the M1 run cleanly at every call site.

The exception fixtures are live-observed, not invented: on VM
scratch (:128 / RPC 5027 / HTTP 8803, 2026-12-08) the scratch DF
was SIGKILLed mid-advance after two slices landed
(102269 -> 102297 -> 102350); the next slice's POST came back
HTTP 503 RPC_ERROR 'advance-clock failed: connection closed by
server while reading 8 bytes (0 received)', which DaemonClient
raises as the RuntimeError below. With the daemon itself down
the same POST raises URLError(ConnectionRefusedError). See
proof/ra3-advance-clock/PROOF.md for the live legs.

_advance_clock itself deliberately does not catch: it propagates
to run(), whose three call sites (noop tick, model-failure tick,
normal tick) each log run_end 'game unreachable during clock
advance: ...' and return 1. No further snapshot or decision is
recorded against a tick that never happened.
"""

import importlib.util
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_SPEC = importlib.util.spec_from_file_location(
    "m1_driver",
    Path(__file__).resolve().parent.parent / "scripts" / "m1_driver.py")
m1_driver = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(m1_driver)

# Live-observed 2026-12-08, scratch DF killed mid-advance
# (request_id varies per call; the rest is verbatim).
LIVE_DF_DEAD = RuntimeError(
    'POST /v1/control/advance-clock -> HTTP 503: {"error": '
    '{"code": "RPC_ERROR", "message": "advance-clock failed: '
    'connection closed by server while reading 8 bytes '
    '(0 received)", "detail": {}}, '
    '"request_id": "a0b085676c7f"}')
# Live-observed 2026-12-08, scratch daemon stopped.
LIVE_DAEMON_DEAD = urllib.error.URLError(
    ConnectionRefusedError(111, "Connection refused"))


def _good_snap(tick=102269):
    return {"tick": tick, "date": "125-04-01", "text": "",
            "sections": {
                "status": "Population: 7 citizens (0 idle, "
                          "0 wounded), 25 animals, 0 hostiles",
                "stocks": "Stocks: drink 38, food 32, wood 124, "
                          "stone 0, brewable plants 1, empty "
                          "barrels 7, food stacks 7."}}


class _Daemon:
    """Stub daemon whose advance-clock POST lands one live-shaped
    slice (102269 -> 102297, +28) and then raises `error`, the
    mid-advance death shape. `fail_first` raises on slice one."""

    def __init__(self, error, *, fail_first=False):
        self.error = error
        self.fail_first = fail_first
        self.advance_calls = 0
        self.snapshots = 0

    def get(self, path, timeout=120):
        if path == "/v1/pause":
            return {"paused": True}
        raise AssertionError(f"unexpected GET {path}")

    def stocks_fresh(self):
        return {"drink_units": 38}

    def daemon_control(self):
        return {"loop_paused": True}

    def units_citizens(self):
        return [{"id": i, "name": f"D{i}"} for i in range(7)]

    def pause_daemon_loop(self):
        return {"ok": True}

    def snapshot(self, fresh=False):
        self.snapshots += 1
        return _good_snap()

    def post(self, path, body=None, timeout=120):
        assert path == "/v1/control/advance-clock", path
        self.advance_calls += 1
        if self.fail_first or self.advance_calls > 1:
            raise self.error
        return {"ok": True, "tick_before": 102269,
                "tick_after": 102297, "advanced": 28,
                "sleep_s": 0.25, "unpaused_s": 0.287}


class TestAdvanceClockTransport(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._n = 0

    def _driver(self, daemon, *, noop=False):
        self._n += 1
        drv = m1_driver.M1Driver.__new__(m1_driver.M1Driver)
        drv.args = SimpleNamespace(
            mock=True, noop=noop, scripted=False, days=1,
            window=2000, max_ticks=5, model="x",
            guidance_off=None,
            out=str(Path(self._tmp.name) / f"log-{self._n}.jsonl"))
        drv.out = Path(drv.args.out)
        drv.daemon = daemon
        drv._catalog = lambda: "{}"
        drv.regrounding_text = None
        drv.tick_no = 0
        drv.stall_ticks = 0
        drv.consecutive_model_failures = 0
        drv.consecutive_snapshot_failures = 0
        drv.query_results = []
        drv.last_action_results = []
        drv.dropped_action_note = ""
        drv.actions_taken = 0
        drv.idle_ticks = 0
        drv.diary_decisions = []
        drv.snap0 = None
        drv.citizens_start_fresh = None
        drv._tick_rate = 97.6
        return drv

    def _run(self, drv):
        store = mock.Mock()
        store.return_value.clear_snapshots.return_value = 0
        with mock.patch("dfagent_harness.store.Store", store), \
                mock.patch("dfagent_harness.store."
                           "default_world_db_path",
                           return_value="/tmp/nope.db"), \
                mock.patch.object(m1_driver.time, "sleep"):
            return drv.run()

    def _records(self, drv):
        out = Path(drv.args.out)
        if not out.exists():
            return []
        return [json.loads(line)
                for line in out.read_text().splitlines() if line]

    def _assert_clean_end(self, drv, daemon, rc):
        self.assertEqual(rc, 1)
        recs = self._records(drv)
        kinds = [r["kind"] for r in recs]
        # run_end is the last record: nothing (no snapshot, no
        # decision) is recorded after the failed advance.
        self.assertEqual(kinds[-1], "run_end")
        reason = recs[-1]["reason"]
        self.assertTrue(
            reason.startswith(
                "game unreachable during clock advance: "),
            reason)
        # snap0 + the one tick snapshot; the loop never took
        # another tick against a phantom clock.
        self.assertEqual(daemon.snapshots, 2)
        return recs

    def test_noop_tick_df_death_mid_advance(self):
        daemon = _Daemon(LIVE_DF_DEAD)
        drv = self._driver(daemon, noop=True)
        recs = self._assert_clean_end(drv, daemon, self._run(drv))
        self.assertIn("connection closed by server",
                      recs[-1]["reason"])
        # The slice that landed before the death is logged; the
        # failed advance writes no clock_advance summary claiming
        # a reached tick.
        slices = [r for r in recs
                  if r["kind"] == "clock_advance_slice"]
        self.assertEqual(
            [(s["tick_before"], s["tick_after"]) for s in slices],
            [(102269, 102297)])
        self.assertEqual(
            [r for r in recs if r["kind"] == "clock_advance"], [])

    def test_normal_tick_df_death_mid_advance(self):
        # Mock route idles (no suggestion), then the normal-tick
        # advance call site takes the same clean exit.
        daemon = _Daemon(LIVE_DF_DEAD)
        drv = self._driver(daemon)
        recs = self._assert_clean_end(drv, daemon, self._run(drv))
        self.assertIn("idle_tick", [r["kind"] for r in recs])

    def test_model_failure_tick_daemon_death(self):
        # Model call fails first; the model-failure branch's
        # advance then hits a dead daemon (URLError shape).
        daemon = _Daemon(LIVE_DAEMON_DEAD, fail_first=True)
        drv = self._driver(daemon)

        def _boom(snap):
            raise RuntimeError("model transport down")

        drv._model_decide = _boom
        recs = self._assert_clean_end(drv, daemon, self._run(drv))
        kinds = [r["kind"] for r in recs]
        self.assertIn("model_failure", kinds)
        self.assertIn("Connection refused", recs[-1]["reason"])

    def test_advance_clock_propagates_without_summary(self):
        # _advance_clock itself: the transport exception escapes
        # (run() owns the clean end), the landed slice is logged,
        # and no summary invents a reached tick.
        daemon = _Daemon(LIVE_DF_DEAD)
        drv = self._driver(daemon, noop=True)
        drv.tick_no = 1
        with self.assertRaises(RuntimeError):
            drv._advance_clock(102269 + 2000, 102269)
        recs = self._records(drv)
        self.assertEqual([r["kind"] for r in recs],
                         ["clock_advance_slice"])


if __name__ == "__main__":
    unittest.main()
