"""Snapshot-route pre-tick warming gate (snapshot-pre-tick-guard).

The 97aea38 flag (_first_tick_in_flight) only covered the window
AFTER the first tick started (~+51-66 s after daemon start). The
~50 s window between daemon start and the first tick's flag was
unguarded: a fetch arriving there took the free lock and ran its
own cold collect (4.5-9.0 s on the small scratch fort, 30-40 s+
on a mature one), delaying cache-warm by +7 to +36 s — the Dec 6
deadlock shape, narrowed to the pre-tick window (live proof
proof/snapshot-endpoint-live-proof/PROOF.md §4).

The fix evaluates the gate at fetch time, from the cache state
itself: while the loop is running and no tick has recorded a
snapshot yet, the fresh path 503s COLLECT_IN_PROGRESS with a
``warming`` detail instead of taking rpc_lock. The flag is gone
(daemon.py no longer sets it; the route no longer reads it).

The tests here pin the cases the deadlock test file does not:

- ?fresh=1 must not barge the warming tick either (test 1).
- A daemon without the _loop_paused attribute (older code, test
  stubs) keeps the old behaviour — the fetch proceeds (test 2).
  The getattr default (paused) is the deliberate choice: a real
  daemon always sets the attribute in __init__.
- The gate must not block an explicit fresh fetch once the cache
  is warm (test 3).
- The warming 503 and the lock-busy 503 are distinguishable by
  the detail: only the warming branch carries ``warming`` (test
  4). The lock-busy branch is reachable only when the gate is
  off (loop paused, or warm cache + ?fresh=1).

Malformed-input rule: the route takes no new input and the gate
parses nothing — it reads two daemon-owned values via getattr
(_last_http_snapshot is None, _loop_paused bool). No
malformed-input table applies; the live proof (PROOF.md) is the
verification for the lifecycle the flag used to carry, and the
offline tests here pin the gate's decision table.
"""
import io
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import assembler as assembler_mod  # noqa: E402
from dfagent_harness import observe as observe_mod  # noqa: E402
from dfagent_harness import read_safety as read_safety_mod  # noqa: E402
from dfagent_harness.events import EventBus  # noqa: E402
from dfagent_harness.server import routes_observe  # noqa: E402
from dfagent_harness.server.context import ServerContext  # noqa: E402
from dfagent_harness.store import Store  # noqa: E402

#: Minimal synthetic state for the route: no game value is asserted
#: from it (the collect is mocked), so it carries no live fixture —
#: drink 100 keeps _needs_still_site False, focus dwarfmode/Default
#: keeps the loop-paused derivations skipped (the stub reports the
#: loop paused only where the test says so).
STATE = {
    "status": {"focus": "dwarfmode/Default", "year_tick": 1000,
               "date": "125-04-15", "citizens": 5, "drink": 100},
    "stocks": {"drink_units": 100},
    "buildings": {"list": []},
    "units": {"citizens": [], "ghosts": []},
}

#: The warm-cache entry the route serves from (same shape the tick's
#: _record_snapshot writes: snap + tick + loop_tick + assembled_at).
WARM_SNAP = {"text": "snap", "tokens": 1, "sections": {},
             "wire_tokens": 1, "tick": 1000, "cuts": [],
             "suggestion": "", "cost": {}}


class _CaptureHandler:
    """A fake BaseHTTPRequestHandler: _json/_error write here."""

    def __init__(self):
        self.status = None
        self.wfile = io.BytesIO()

    def send_response(self, status):
        self.status = status

    def send_header(self, _name, _value):
        pass

    def end_headers(self):
        pass

    @property
    def payload(self):
        return json.loads(self.wfile.getvalue().decode())


class _StubDaemon:
    """The daemon surface the snapshot route touches."""

    def __init__(self, tmp, loop_paused=False):
        self.store = Store(Path(tmp) / "world.db")
        self.planner = None
        self._sites_cache = []
        self._sites_cache_at = time.monotonic()
        self._placement_cache = {}
        self._trading_cache = None
        self._ghosts_cache = []
        self._farm_plan = None
        self._loop_paused = loop_paused
        self._dig_site = None
        self._gather_box = None
        self._gather_brewable_unmarked = None
        self._last_http_snapshot = None

    def _derive_sites(self, state):
        raise AssertionError("_derive_sites must not run in this test")

    def get_placement(self, kind, width, height):
        raise AssertionError("get_placement must not run in this test")


class _BareDaemon(_StubDaemon):
    """A daemon without the _loop_paused attribute (older code,
    test stubs): the route's getattr default must keep the old
    behaviour — the fetch proceeds."""

    def __init__(self, tmp):
        super().__init__(tmp)
        del self._loop_paused
        del self._last_http_snapshot


class SnapshotPreTickGuardTests(unittest.TestCase):
    """GET /v1/snapshot must 503 while the cache is warming."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._patchers = []
        self.collect_calls = []

    def tearDown(self):
        for p in self._patchers:
            p.stop()
        self.tmp.cleanup()

    def _setup_route_patches(self):
        """Patch the route's collect / paused_read / assemble once
        for the test. The collect is a recording fake; paused_read
        runs the read inline; assemble returns a minimal
        snapshot."""
        calls = self.collect_calls

        def _collect(_client):
            calls.append(time.monotonic())
            return dict(STATE)

        collect = mock.patch.object(
            observe_mod, "collect", side_effect=_collect)
        paused = mock.patch.object(
            read_safety_mod, "paused_read",
            side_effect=lambda _client, fn: fn())
        self._patchers.extend([collect, paused])
        collect.start()
        paused.start()

        def _fake(state, **kw):
            return dict(WARM_SNAP)

        spy = mock.patch.object(
            assembler_mod, "assemble", side_effect=_fake)
        self._patchers.append(spy)
        spy.start()

    def _call_snapshot(self, daemon, rpc_lock, query=None):
        """Hit routes_observe.snapshot() for real (patches must be
        set up first via _setup_route_patches). Returns (handler,
        collect calls since the previous call)."""
        ctx = ServerContext(
            bus=EventBus(), client=object(), poller=None,
            daemon=daemon, token="x" * 32,
            rpc_lock=rpc_lock,
            started=time.monotonic(), allow_raw_actions=False,
            spatial_cache={"areas": None, "survey": None})
        before = len(self.collect_calls)
        handler = _CaptureHandler()
        routes_observe.snapshot(ctx, handler, query or {},
                                "/v1/snapshot", None)
        return handler, len(self.collect_calls) - before

    def _daemon(self, warm=False, loop_paused=False):
        daemon = _StubDaemon(self.tmp.name, loop_paused=loop_paused)
        if warm:
            daemon._last_http_snapshot = {
                "snap": dict(WARM_SNAP), "tick": 1000,
                "loop_tick": 5, "assembled_at": time.monotonic()}
        return daemon

    def test_fresh_param_loop_running_empty_cache_returns_503(self):
        """?fresh=1 with the loop running and the cache empty:
        503 COLLECT_IN_PROGRESS with the warming detail, collect
        never runs. An explicit fresh request must not barge the
        warming tick either — it would hold the lock for the
        whole cold collect exactly like a plain fetch."""
        self._setup_route_patches()
        handler, n_collect = self._call_snapshot(
            self._daemon(), threading.RLock(), query={"fresh": ["1"]})
        self.assertEqual(handler.status, 503)
        self.assertEqual(handler.payload["error"]["code"],
                         "COLLECT_IN_PROGRESS")
        self.assertTrue(handler.payload["error"]["detail"]
                        ["warming"])
        self.assertEqual(n_collect, 0)

    def test_bare_daemon_without_loop_paused_attr_proceeds(self):
        """A daemon without _loop_paused (and without
        _last_http_snapshot): the fetch proceeds — 200, one
        collect. The getattr default (paused) is what keeps the
        old behaviour for stubs and older code; a real daemon
        always sets the attribute in __init__."""
        self._setup_route_patches()
        handler, n_collect = self._call_snapshot(
            _BareDaemon(self.tmp.name), threading.RLock())
        self.assertEqual(handler.status, 200)
        self.assertEqual(n_collect, 1)
        self.assertTrue(handler.payload["fresh"])

    def test_fresh_param_warm_cache_loop_running_collects(self):
        """Warm cache + ?fresh=1 + loop running + lock free: the
        explicit fresh collect still proceeds — 200, one
        collect. The gate only covers the warming window; once a
        tick has landed, a caller that explicitly asks for fresh
        may pay for a collect (guarded by the try-acquire)."""
        self._setup_route_patches()
        handler, n_collect = self._call_snapshot(
            self._daemon(warm=True), threading.RLock(),
            query={"fresh": ["1"]})
        self.assertEqual(handler.status, 200)
        self.assertEqual(n_collect, 1)
        self.assertTrue(handler.payload["fresh"])

    def test_loop_paused_lock_held_returns_lock_busy_503(self):
        """Loop paused + cache empty + lock held by another
        thread: 503 COLLECT_IN_PROGRESS from the lock-busy
        branch — and its detail carries NO ``warming`` key, so
        the two 503 branches stay distinguishable. The warming
        gate is off (loop paused); the try-acquire is what
        fails fast here. On the old code the route blocks on
        `with ctx.rpc_lock:` and the worker never returns."""
        lock = threading.RLock()
        lock.acquire()
        result = {}
        self._setup_route_patches()
        try:
            def _run():
                handler, n_collect = self._call_snapshot(
                    self._daemon(loop_paused=True), lock)
                result["handler"] = handler
                result["n_collect"] = n_collect

            th = threading.Thread(target=_run, daemon=True)
            th.start()
            th.join(timeout=5.0)
        finally:
            lock.release()
        self.assertFalse(th.is_alive(),
                         "route call blocked on rpc_lock (old code)")
        self.assertEqual(result["handler"].status, 503)
        self.assertEqual(result["handler"].payload["error"]["code"],
                         "COLLECT_IN_PROGRESS")
        # The lock-busy branch names no gate: its detail is empty
        # (the route cannot say whether the first tick is in
        # flight), which is also what distinguishes it from the
        # warming branch's {"warming": true}.
        self.assertEqual(
            result["handler"].payload["error"]["detail"], {})
        self.assertEqual(result["n_collect"], 0)


if __name__ == "__main__":
    unittest.main()
