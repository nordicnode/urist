"""VG-1 + VG-5: early HTTP bind with honest starting health,
and item-values probe backoff. Offline; no DF/daemon/scratch.

VG-1: HTTP used to bind only after the ~80-150 s startup
collect/backfill, so /v1/health was empty for minutes and
stops timed out blind. Now the server binds first, health
reports starting/phase, non-health routes 503 until ready,
the planner starts only after init, a startup failure frees
the port, and a stop during startup aborts init.

VG-5: a failing item-values probe retried every planner tick
and journaled a trading_error per tick. The attempt is now
stamped, retries happen at ITEM_VALUES_REPROBE_S, and one
trading_error is journaled per interval.
"""

import importlib.util
import json
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import daemon as daemon_mod  # noqa: E402
from dfagent_harness.daemon import (  # noqa: E402
    ITEM_VALUES_REPROBE_S, Daemon, DaemonConfig)
from dfagent_harness.events import EventBus  # noqa: E402
from dfagent_harness.server import create_server  # noqa: E402

_SPEC = importlib.util.spec_from_file_location(
    "dfh_startup",
    Path(__file__).resolve().parent.parent / "scripts" / "dfh.py")
dfh = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(dfh)


def _get(port, path):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode())


def _post(port, path, body):
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode())


class _BlockingClient:
    """Fake DFHackClient whose connect() blocks until released,
    standing in for the long startup collect/backfill."""

    def __init__(self, entered, release):
        self.entered = entered
        self.release = release

    def connect(self):
        self.entered.set()
        self.release.wait(timeout=10)

    def get_version(self):
        return {"dwarf_fortress_version": "0.47.05"}

    def close(self):
        pass


class EarlyBindTests(unittest.TestCase):
    def _daemon(self, tmp):
        cfg = DaemonConfig(display=":98", http_port=0, no_auth=True)
        return Daemon(config=cfg, state_dir=Path(tmp))

    def test_health_answers_starting_while_init_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            entered, release = threading.Event(), threading.Event()
            fake = _BlockingClient(entered, release)
            errors = []

            def run_start():
                try:
                    daemon.start()
                except BaseException as exc:  # noqa: BLE001
                    errors.append(exc)

            with mock.patch.object(
                    daemon_mod, "DFHackClient",
                    lambda *a, **k: fake):
                thread = threading.Thread(target=run_start)
                thread.start()
                try:
                    self.assertTrue(entered.wait(timeout=5),
                                    "init never reached connect")
                    # Bind ordering: HTTP answers health BEFORE
                    # init completes (connect still blocked).
                    self.assertIsNotNone(daemon.server)
                    port = daemon.server.server_address[1]
                    status, body = _get(port, "/v1/health")
                    self.assertEqual(status, 200)
                    self.assertTrue(body["ok"])
                    self.assertFalse(body["ready"])
                    self.assertTrue(body["starting"])
                    self.assertEqual(body["startup_phase"],
                                     "connecting")
                    self.assertIsNone(body["startup_error"])
                    # No route serves pre-init state as fresh.
                    for path in ("/v1/status", "/v1/snapshot",
                                 "/v1/journal", "/v1/state"):
                        code, payload = _get(port, path)
                        self.assertEqual(code, 503, path)
                        self.assertEqual(
                            payload["error"]["code"],
                            "DAEMON_STARTING", path)
                        self.assertEqual(
                            payload["error"]["detail"]
                            ["startup"]["phase"], "connecting")
                    code, payload = _post(
                        port, "/v1/control/daemon/pause", {})
                    self.assertEqual(code, 503)
                    self.assertEqual(payload["error"]["code"],
                                     "DAEMON_STARTING")
                    # Planner has not started during init.
                    self.assertIsNone(daemon.planner)
                    self.assertIsNone(daemon._planner_thread)
                finally:
                    # Stop requested during startup: init aborts
                    # at the next checkpoint, planner never
                    # starts, port is freed.
                    daemon._stop.set()
                    release.set()
                    thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(daemon.startup_status()["phase"],
                             "stopping")
            self.assertIsNone(daemon.planner)
            self.assertIsNone(daemon.server)
            # serve_forever after an aborted startup is a clean
            # stop, not "daemon not started".
            daemon.serve_forever()
            self.assertTrue(daemon._stopped)

    def test_startup_failure_frees_port_and_reports_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            seen_port = []

            class _FailingClient:
                def connect(self):
                    seen_port.append(
                        daemon.server.server_address[1])
                    raise RuntimeError("no DF here")

                def close(self):
                    pass

            with mock.patch.object(
                    daemon_mod, "DFHackClient",
                    lambda *a, **k: _FailingClient()):
                with self.assertRaisesRegex(RuntimeError,
                                            "no DF here"):
                    daemon.start()
            status = daemon.startup_status()
            self.assertEqual(status["phase"], "failed")
            self.assertFalse(status["ready"])
            self.assertIn("no DF here", status["error"])
            self.assertIsNone(daemon.server)
            # The early-bound port was freed, not left squatting.
            sock = socket.socket()
            try:
                sock.bind(("127.0.0.1", seen_port[0]))
            finally:
                sock.close()
            daemon.journal.close()
            daemon.store.close()

    def test_gate_lifts_when_ready_and_health_reports_ready(self):
        class _StubDaemon:
            def __init__(self):
                self.phase = "seeding"

            def startup_status(self):
                return {"ready": self.phase == "ready",
                        "starting": self.phase != "ready",
                        "phase": self.phase, "error": None,
                        "elapsed_s": 1.0}

            def status(self):
                return {"loop_paused": False}

        stub = _StubDaemon()
        server = create_server(EventBus(), host="127.0.0.1", port=0,
                               daemon=stub)
        thread = threading.Thread(target=server.serve_forever,
                                  daemon=True)
        thread.start()
        port = server.server_address[1]
        try:
            code, body = _get(port, "/v1/health")
            self.assertEqual(code, 200)
            self.assertTrue(body["starting"])
            self.assertEqual(body["startup_phase"], "seeding")
            code, _ = _get(port, "/v1/control/daemon")
            self.assertEqual(code, 503)
            stub.phase = "ready"
            code, body = _get(port, "/v1/health")
            self.assertTrue(body["ready"])
            self.assertFalse(body["starting"])
            code, body = _get(port, "/v1/control/daemon")
            self.assertEqual(code, 200)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_malformed_startup_status_fails_closed(self):
        # Malformed-input table: a raising/garbage
        # startup_status gates routes and health says starting.
        for bad in ("raise", None, "ready", 42, []):
            with self.subTest(bad=bad):
                class _Bad:
                    def startup_status(self):
                        if bad == "raise":
                            raise RuntimeError("boom")
                        return bad

                    def status(self):
                        return {}

                server = create_server(
                    EventBus(), host="127.0.0.1", port=0,
                    daemon=_Bad())
                thread = threading.Thread(
                    target=server.serve_forever, daemon=True)
                thread.start()
                port = server.server_address[1]
                try:
                    code, body = _get(port, "/v1/health")
                    self.assertEqual(code, 200)
                    self.assertFalse(body["ready"])
                    self.assertTrue(body["starting"])
                    code, payload = _get(port, "/v1/control/daemon")
                    self.assertEqual(code, 503)
                    self.assertEqual(payload["error"]["code"],
                                     "DAEMON_STARTING")
                finally:
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=5)

    def test_no_daemon_health_is_ready(self):
        server = create_server(EventBus(), host="127.0.0.1", port=0)
        thread = threading.Thread(target=server.serve_forever,
                                  daemon=True)
        thread.start()
        try:
            code, body = _get(server.server_address[1],
                              "/v1/health")
            self.assertEqual(code, 200)
            self.assertTrue(body["ready"])
            self.assertFalse(body["starting"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_dfh_wait_healthy_waits_for_ready(self):
        config = dfh.DaemonConfig()
        answers = iter([
            {"ok": True, "daemon": "dfh/phase4", "ready": False,
             "starting": True, "startup_phase": "seeding"},
            {"ok": True, "daemon": "dfh/phase4", "ready": False,
             "starting": True, "startup_phase": "seeding"},
            {"ok": True, "daemon": "dfh/phase4", "ready": True},
        ])
        with mock.patch.object(dfh, "_http_get",
                               side_effect=lambda *a, **k:
                               next(answers)), \
                mock.patch.object(dfh.time, "sleep",
                                  lambda _s: None):
            self.assertTrue(dfh._wait_healthy(config, None,
                                              timeout=30))
        # Still starting at timeout: not healthy.
        with mock.patch.object(
                dfh, "_http_get",
                return_value={"ok": True, "daemon": "dfh/phase4",
                              "ready": False}):
            self.assertFalse(dfh._wait_healthy(config, None,
                                               timeout=0.2))
        # Pre-VG-1 health (no ready field) counts as ready.
        with mock.patch.object(
                dfh, "_http_get",
                return_value={"ok": True, "daemon": "dfh/phase4"}):
            self.assertTrue(dfh._wait_healthy(config, None,
                                              timeout=30))


class ItemValuesBackoffTests(unittest.TestCase):
    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
        daemon.server = mock.Mock()
        daemon.client = mock.Mock()
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _trading_errors(self, daemon):
        return [e for e in daemon.journal.recent_events(limit=50)
                if e["kind"] == "trading_error"]

    def _goblet(self):
        return {"id": 1, "type": "GOBLET", "subtype": 0,
                "name": "copper goblet",
                "material": "INORGANIC:COPPER", "mat_type": 0,
                "mat_index": 1, "material_value": 2, "quality": 0,
                "stack_size": 1, "value": 20, "base_value": 10,
                "weight": 2, "weight_source": "calculateWeight",
                "artifact": False, "foreign": False,
                "on_ground": False, "in_container": False,
                "empty": None, "can_trade": True, "mandated": False,
                "container_material": None, "decorations": [],
                "meal_ingredients": None}

    def test_failing_probe_retries_at_interval_not_every_tick(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = {"stocks": {}, "status": {}}
            with mock.patch(
                    "dfagent_harness.observe.run_item_values_dump",
                    return_value={"ok": False,
                                  "error": "boom"}) as probe:
                for _ in range(5):
                    sell, status = daemon._derive_sell_list(
                        state, None)
                    self.assertIsNone(sell)
                    self.assertIn("sell list probe failed", status)
                # One attempt, one journal row, across 5 ticks.
                self.assertEqual(probe.call_count, 1)
                self.assertEqual(len(self._trading_errors(daemon)),
                                 1)
                self.assertIn("retry in", status)
                # Attempt stamp is ~now, not the success-only 0.
                self.assertGreater(daemon._item_values_at, 0)
                self.assertLess(
                    time.monotonic() - daemon._item_values_at, 60)
                # After the reprobe interval: exactly one retry
                # and one more journal row.
                daemon._item_values_at = (
                    time.monotonic() - ITEM_VALUES_REPROBE_S - 1)
                daemon._derive_sell_list(state, None)
                daemon._derive_sell_list(state, None)
                self.assertEqual(probe.call_count, 2)
                self.assertEqual(len(self._trading_errors(daemon)),
                                 2)
            self._close(daemon)

    def test_injected_exception_backs_off_and_recovers(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = {"stocks": {}, "status": {}}
            dump = {"ok": True, "records": [self._goblet()]}
            with mock.patch(
                    "dfagent_harness.observe.run_item_values_dump",
                    side_effect=[RuntimeError("rpc dead"),
                                 dump]) as probe:
                sell, status = daemon._derive_sell_list(state, None)
                self.assertIsNone(sell)
                self.assertIn("rpc dead", status)
                sell, _ = daemon._derive_sell_list(state, None)
                self.assertIsNone(sell)
                self.assertEqual(probe.call_count, 1)
                daemon._item_values_at = (
                    time.monotonic() - ITEM_VALUES_REPROBE_S - 1)
                sell, status = daemon._derive_sell_list(state, None)
                self.assertIsNotNone(sell)
                self.assertIsNone(daemon._item_values_error)
                self.assertEqual(probe.call_count, 2)
            self._close(daemon)

    def test_failed_reprobe_does_not_serve_stale_goods(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = {"stocks": {}, "status": {}}
            dump = {"ok": True, "records": [self._goblet()]}
            with mock.patch(
                    "dfagent_harness.observe.run_item_values_dump",
                    side_effect=[dump,
                                 {"ok": False, "error": "boom"}]
                    ) as probe:
                sell, _ = daemon._derive_sell_list(state, None)
                self.assertIsNotNone(sell)
                daemon._item_values_at = (
                    time.monotonic() - ITEM_VALUES_REPROBE_S - 1)
                sell, status = daemon._derive_sell_list(state, None)
                self.assertIsNone(sell)
                self.assertIn("boom", status)
                # Within the backoff interval the previously
                # cached goods are NOT rebuilt into a sell list
                # presented as fresh, and no new probe/journal.
                sell, status = daemon._derive_sell_list(state, None)
                self.assertIsNone(sell)
                self.assertIn("retry in", status)
                self.assertEqual(probe.call_count, 2)
                self.assertEqual(len(self._trading_errors(daemon)),
                                 1)
            self._close(daemon)

    def test_no_client_does_not_stamp_attempt(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = None
            sell, status = daemon._derive_sell_list(
                {"stocks": {}, "status": {}}, None)
            self.assertIsNone(sell)
            self.assertIn("no DFHack client", status)
            self.assertEqual(daemon._item_values_at, float('-inf'))
            self._close(daemon)


if __name__ == "__main__":
    unittest.main()
