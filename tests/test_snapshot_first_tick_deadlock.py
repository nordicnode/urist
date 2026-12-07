"""Snapshot-route first-tick priority (planner-first-tick-deadlock).

Live grounding (scratch, 2026-12-06, mature save region2-00125-04-01
at tick 117741, daemon restarted, 6 concurrent /v1/snapshot fetchers
in a tight loop — proof/planner-first-tick-deadlock/repro2.log +
repro2-threads.log):

- BEFORE (origin/main): the planner's first decision landed at +120 s
  (vs +50 s uncontended, repro v1 with 45 s-apart fetches); the
  planner sat at 0 CPU, wchan futex_wait, decisions 0, prompt 503
  for the whole cold window. Thread stacks from /v1/debug/threads
  name the mechanism — it is NOT the AB-BA deadlock the brief
  hypothesised. There is one lock the planner starves on,
  Daemon.lock (the server's rpc_lock), plus a second serialization
  point that stretches every holder's turn, DFHackClient._lock:
  a snapshot handler holds rpc_lock (routes_observe.py:172) and
  waits on client._lock (client.py:274) while the planner holds
  client._lock for its own unguarded RPC read
  (_compute_trading -> _derive_sell_list -> run_item_values_dump,
  no rpc_lock held); the planner then waits on rpc_lock again
  (_nobles:7361, _run_water_scan:10007, _planner_tick:3923) while
  the next fetchers barge ahead of it on the unfair RLock. Each
  fresh fetch held rpc_lock 21-27 s under contention (4.2 s
  uncontended), and the cache is empty until the first tick's
  _record_snapshot — so every fetch before the first tick is a
  fresh collect, and the planner's first tick is delayed
  indefinitely under dense-enough pressure (live S2: 0 decisions
  in 9+ min across two restarts; the third restart, with no
  snapshot fetches, landed 12 decisions in ~5 min).

The fix (this branch) has two parts, both pinned here at the route:

1. Cache-warming gate: while the loop is running and no tick has
   recorded a snapshot yet, the fresh path 503s
   COLLECT_IN_PROGRESS instead of taking rpc_lock. The gate is
   evaluated at fetch time from the cache state itself — the
   97aea38 flag it replaced (_first_tick_in_flight, set only
   once the first tick started) left the ~50 s pre-tick window
   unguarded, and a fetch arriving there took the free lock and
   ran its own cold collect (snapshot-pre-tick-guard,
   2026-12-07: the flag is gone; the route reads
   _last_http_snapshot is None + not _loop_paused). Once the
   first tick lands, no new fetch can take the lock ahead of
   the warming tick — at most one in-flight fetch's collect can
   delay the tick. A paused loop never ticks, so its fetches
   still proceed (the m1_driver decision path).
2. Never queue: the fresh path takes rpc_lock with a non-blocking
   acquire; a busy lock reads as a collect in flight and 503s
   COLLECT_IN_PROGRESS instead of hanging behind it. The same
   try-acquire guards the two later re-acquisitions (_derive_sites,
   get_placement), which degrade to no-sites instead of queueing.

The cached path is untouched (it takes no lock) and a snapshot is
never a stale one labelled fresh: the 503 carries no snapshot at
all, and the cached answer keeps its fresh=false label plus tick
and age.

Tests 2, 3 and 5 are the deterministic regressions: on the old
code the route call blocks on the lock (test 2/5) or takes the
free lock and collects (test 3), so the worker never returns in
time / the collect runs — both fail. Test 7 models the wedge
shape end to end (planner thread + dense fetchers + a simulated
slow collect) and fails on the old code through its fetch-count
bound. Tests 1, 4 and 6 pin the behaviour that must NOT change.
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
#: loop running).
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

    def __init__(self, tmp):
        self.store = Store(Path(tmp) / "world.db")
        self.planner = None
        self._sites_cache = []
        self._sites_cache_at = time.monotonic()
        self._placement_cache = {}
        self._trading_cache = None
        self._ghosts_cache = []
        self._farm_plan = None
        self._loop_paused = False
        self._dig_site = None
        self._gather_box = None
        self._gather_brewable_unmarked = None
        self._last_http_snapshot = None

    def _derive_sites(self, state):
        raise AssertionError("_derive_sites must not run in this test")

    def get_placement(self, kind, width, height):
        raise AssertionError("get_placement must not run in this test")


class SnapshotFirstTickTests(unittest.TestCase):
    """GET /v1/snapshot must not wedge the planner's first tick."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._patchers = []
        self.collect_calls = []

    def tearDown(self):
        for p in self._patchers:
            p.stop()
        self.tmp.cleanup()

    def _setup_route_patches(self, collect_delay=0.0):
        """Patch the route's collect / paused_read / assemble once
        for the test. The collect is a recording fake (optionally
        slow, for the wedge-shape test); paused_read runs the read
        inline; assemble returns a minimal snapshot."""
        calls = self.collect_calls

        def _collect(_client):
            calls.append(time.monotonic())
            if collect_delay:
                time.sleep(collect_delay)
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
        daemon = _StubDaemon(self.tmp.name)
        daemon._loop_paused = loop_paused
        if warm:
            daemon._last_http_snapshot = {
                "snap": dict(WARM_SNAP), "tick": 1000,
                "loop_tick": 5, "assembled_at": time.monotonic()}
        return daemon

    def test_cache_hit_serves_without_lock(self):
        """The cached path takes no lock: warm cache + lock held
        elsewhere still serves 200, collect never runs."""
        self._setup_route_patches()
        lock = threading.RLock()
        lock.acquire()
        try:
            handler, n_collect = self._call_snapshot(
                self._daemon(warm=True), lock)
        finally:
            lock.release()
        self.assertEqual(handler.status, 200)
        self.assertEqual(n_collect, 0)
        self.assertFalse(handler.payload["fresh"])

    def test_empty_cache_lock_held_returns_503_without_collect(self):
        """Empty cache + loop running + lock held by another
        thread: 503 COLLECT_IN_PROGRESS, collect never runs, and
        the call returns promptly instead of queueing behind the
        holder. The warming gate fires first here (loop running,
        nothing recorded) — the lock-busy branch itself is pinned
        separately in test_snapshot_pre_tick_guard (loop paused,
        lock held). On the old code the route blocks on
        `with ctx.rpc_lock:` and the worker never returns."""
        lock = threading.RLock()
        lock.acquire()
        result = {}
        self._setup_route_patches()
        try:
            def _run():
                handler, n_collect = self._call_snapshot(
                    self._daemon(), lock)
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
        self.assertEqual(result["n_collect"], 0)

    def test_empty_cache_loop_running_returns_503(self):
        """Empty cache + loop running + lock FREE: 503
        COLLECT_IN_PROGRESS with the warming detail, collect
        never runs. This is the pre-tick window: the first tick
        has not started yet, so no flag could be set — the gate
        is the cache state itself (loop running, nothing
        recorded). On the old code (97aea38 flag only) the route
        took the free lock, collected, and returned 200."""
        self._setup_route_patches()
        handler, n_collect = self._call_snapshot(
            self._daemon(), threading.RLock())
        self.assertEqual(handler.status, 503)
        self.assertEqual(handler.payload["error"]["code"],
                         "COLLECT_IN_PROGRESS")
        self.assertTrue(handler.payload["error"]["detail"]
                        ["warming"])
        self.assertNotIn("first_tick_in_flight",
                         handler.payload["error"]["detail"])
        self.assertEqual(n_collect, 0)

    def test_empty_cache_loop_paused_collects(self):
        """Empty cache, lock free, loop PAUSED: the fresh path
        proceeds exactly as before — 200, one collect. A paused
        loop never ticks, so there is no warming tick to protect;
        this is the m1_driver decision path, and the gate must
        not close it."""
        self._setup_route_patches()
        handler, n_collect = self._call_snapshot(
            self._daemon(loop_paused=True), threading.RLock())
        self.assertEqual(handler.status, 200)
        self.assertEqual(n_collect, 1)
        self.assertTrue(handler.payload["fresh"])

    def test_fresh_param_lock_held_returns_503(self):
        """?fresh=1 with a warm cache + lock held: the explicit
        fresh collect also fails fast instead of queueing."""
        lock = threading.RLock()
        lock.acquire()
        result = {}
        self._setup_route_patches()
        try:
            def _run():
                handler, n_collect = self._call_snapshot(
                    self._daemon(warm=True), lock,
                    query={"fresh": ["1"]})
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
        self.assertEqual(result["n_collect"], 0)

    def test_warming_gate_does_not_block_cached(self):
        """The gate only covers the fresh path: warm cache + loop
        running still serves 200 from cache."""
        self._setup_route_patches()
        handler, n_collect = self._call_snapshot(
            self._daemon(warm=True), threading.RLock())
        self.assertEqual(handler.status, 200)
        self.assertEqual(n_collect, 0)
        self.assertFalse(handler.payload["fresh"])

    def test_dense_fetchers_do_not_starve_planner(self):
        """Wedge shape end to end: 4 fetchers hammer the route
        with the loop running and the cache empty (the pre-tick /
        first-tick window) while a planner thread waits to
        acquire rpc_lock for its collect. With the fix every
        fetch 503s without touching the lock, so the planner
        acquires at once; on the old code each fetch takes the
        lock for its (simulated 0.5 s) collect, so ~8 fetches
        land in 1 s and the planner waits behind them. The
        fetch-count bound is the deterministic old-code failure;
        the planner latency is the shape assertion."""
        lock = threading.RLock()
        daemon = self._daemon()
        stop = threading.Event()
        counts = {"ok": 0, "busy": 0}
        # Patches once: the simulated slow collect (0.5 s) is what
        # a fetch would hold the lock for on the old code.
        self._setup_route_patches(collect_delay=0.5)

        def _fetcher():
            while not stop.is_set():
                handler, _ = self._call_snapshot(daemon, lock)
                if handler.status == 503:
                    counts["busy"] += 1
                elif handler.status == 200:
                    counts["ok"] += 1

        fetchers = [threading.Thread(target=_fetcher, daemon=True)
                    for _ in range(4)]
        planner_latency = {}

        def _planner():
            t0 = time.monotonic()
            with lock:
                planner_latency["s"] = time.monotonic() - t0
                time.sleep(0.05)

        for th in fetchers:
            th.start()
        planner = threading.Thread(target=_planner, daemon=True)
        t_start = time.monotonic()
        planner.start()
        # Fixed 1 s fetch window: the planner must acquire inside
        # it, while the fetchers keep hammering.
        time.sleep(1.0)
        stop.set()
        for th in fetchers:
            th.join(timeout=5.0)
        planner.join(timeout=5.0)
        self.assertFalse(planner.is_alive(),
                         "planner thread never got rpc_lock")
        # Fixed code: every fetch 503s in ~ms (no lock, no
        # collect), so 4 fetchers land far more than the ~8
        # slow collects the old code manages in 1 s.
        self.assertGreater(counts["busy"], 50,
                           f"fetchers took the lock: {counts}")
        self.assertEqual(counts["ok"], 0)
        self.assertEqual(self.collect_calls, [])
        # The planner waited on a lock no fetcher ever took.
        self.assertLess(planner_latency["s"], 1.0)
        self.assertLess(time.monotonic() - t_start, 5.0)


if __name__ == "__main__":
    unittest.main()
