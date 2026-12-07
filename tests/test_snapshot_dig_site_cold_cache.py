"""Snapshot-route dig-site cold cache (gather-family-cold-cache follow-up).

Live grounding (this track, 2026-12-06, scratch fort, pristine
337-04-08, loop paused — the gather track's own setup):
- BEFORE (origin/main dc0aec9, true daemon restart, loop paused):
  GET /v1/snapshot renders `Dig: no derived dig site` even though
  a site exists, and _derive_dig_site never ran — the 61f55a2
  warm-up lives in _planner_tick, which returns at once while the
  loop is paused.
- AFTER (this branch, same fort, true restart): the same fetch
  renders `Dig (deep): down-stair at (92,93) into the stone below
  the dug room — the shallow room is dug out, so the fort digs
  deeper for stone. To dig, propose designate_dig with no box or
  mode — the harness digs this site.` (Areas (29); the pristine
  fort's shallow room is already dug out, so the derivation goes
  deep — the live site is a deep one, not the shallow fixture
  below).

Root cause (same gap class as VG-16 ghosts, and the gather
family's sibling): the daemon's _dig_site is warmed only inside
the planner tick, so with the loop paused the HTTP snapshot
route's fresh-collect assemble only ever sees the cold (None)
cache. The fix derives once in the route, from the
just-collected state, when the loop is paused — the 61f55a2
warm-up, at the route instead of the tick. One derivation per
fetch (each fetch is one decision tick in driver mode); never
derived when the loop is running (the tick owns the one
derivation per tick); a failed derivation leaves the cache cold
(the fail-closed line, never a guessed site).

Second layer, found live: the derivation itself early-returns
None while the areas cache is cold, and the areas cache is
warmed only in the tick path too (_warm_areas at daemon start
runs before any fort is loaded; the tick-time warm never runs
while paused) — the first AFTER run rendered Areas (0) and the
derivation was a no-op. So the route warms the areas first,
through the daemon's own best-effort _warm_areas (no-op when
warm; the ~10-15 s scan runs once per restart). The warm sits
after the gather block on purpose: the gather derivation
degrades gracefully without areas and its proof ran with cold
areas, so its inputs stay exactly as proven. Side effect,
recorded: the snapshot's Areas section populates too.

Third layer, found live: the start-time warm can POISON the
cache — run before any fort is loaded, get_areas caches the
empty derivation (0 areas, surface_z -1) as a truthy dict, and
_warm_areas treats any truthy dict as warm, so it no-ops forever
while the derivation still finds no Surface (live: /v1/areas
returned the cached 0 areas in 1.4 s; ?refresh=true re-scanned
in 19 s and found 29 areas, surface_z 65). So when the cached
area list is empty AND a fort is loaded (status focus
dwarfmode/Default), the route refreshes once through
ctx.get_areas(refresh=True). No fort loaded means no refresh.

These tests pin the fix AT THE ROUTE, offline: a stubbed
ServerContext + a stubbed daemon (cold/warm dig cache, loop
paused/running, spies for _warm_areas and _derive_dig_site
returning the live site) + a monkeypatched collect/paused_read
and a recording fake for ServerContext.get_areas. The wiring
tests spy on assembler.assemble's dig_site kwarg; the rendering
tests let assemble run for real and assert the Dig section.
"""

import copy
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

from test_lp21_diagnosis import LOGEM_BREAKING  # noqa: E402
from test_vg15_dead_exclusion import (  # noqa: E402
    _state_0422_with_dead,
)

from dfagent_harness import assembler as assembler_mod  # noqa: E402
from dfagent_harness import observe as observe_mod  # noqa: E402
from dfagent_harness import read_safety as read_safety_mod  # noqa: E402
from dfagent_harness.events import EventBus  # noqa: E402
from dfagent_harness.server import routes_observe  # noqa: E402
from dfagent_harness.server.context import ServerContext  # noqa: E402
from dfagent_harness.store import Store  # noqa: E402

#: Live-observed site fixture (61f55a2 cold-cache proof-before,
#: tick 393642): down-stair at (7,87,50) with a 7x7 room one level
#: below. This track's own pristine fort derived a DEEP site
#: instead (down-stair at (92,93) — its shallow room is already
#: dug out), quoted in the module docstring; the fixture keeps
#: the shallow shape because the full deep dict is not observable
#: from the snapshot text, and the route wiring it pins does not
#: depend on the stage.
LIVE_SITE = {"stairs": [7, 87, 50],
             "room": [4, 84, 49, 10, 90, 49],
             "stage": "stairs",
             "reason": "down-stair at (7,87,50)",
             "surface_z": 50}
#: A different (stale) site, for the freshness test: the route
#: must re-derive while paused, never hand assemble the stale one.
STALE_SITE = {"stairs": [92, 94, 54],
              "room": [89, 91, 53, 95, 97, 53],
              "stage": "stairs",
              "reason": "down-stair at (92,94,54)",
              "surface_z": 54}
#: A warm areas cache (non-empty list), for the refresh-skip test.
WARM_AREAS = {"areas": [{"id": 1, "kind": "surface",
                         "name": "Surface",
                         "bbox": {"x0": 0, "y0": 0, "z0": 65,
                                  "x1": 191, "y1": 191, "z1": 65},
                         "blocks": 100}],
              "surface_z": 65}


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
    """The daemon surface the snapshot route touches, plus the
    dig cache and spies for _warm_areas / _derive_dig_site."""

    def __init__(self, tmp, loop_paused, dig_site, derive=None,
                 warm=None):
        self.store = Store(Path(tmp) / "world.db")
        self.planner = None
        self._sites_cache = []
        self._sites_cache_at = time.monotonic()
        self._placement_cache = {}
        self._trading_cache = None
        self._ghosts_cache = []
        self._farm_plan = None
        self._loop_paused = loop_paused
        self._dig_site = dig_site
        self._gather_box = None
        self._gather_brewable_unmarked = None
        self.derive_calls = []
        self.warm_calls = []
        self._derive_impl = derive
        self._warm_impl = warm

    def _warm_areas(self):
        self.warm_calls.append(1)
        if self._warm_impl is not None:
            return self._warm_impl(self)
        return True

    def _derive_dig_site(self, state):
        self.derive_calls.append(state)
        if self._derive_impl is not None:
            return self._derive_impl(self, state)
        self._dig_site = dict(LIVE_SITE)
        return self._dig_site


def _live_derive(daemon, state):
    daemon._dig_site = dict(LIVE_SITE)
    return daemon._dig_site


def _none_derive(daemon, state):
    # The real derivation's cold-areas early return: no site.
    daemon._dig_site = None
    return None


def _failing_derive(daemon, state):
    raise RuntimeError("probe wedged")


def _failing_warm(daemon):
    return False


class DigSiteColdCacheRouteTests(unittest.TestCase):
    """GET /v1/snapshot derives the dig site when the loop is
    paused and the cache is cold — and only then."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._patchers = []

    def tearDown(self):
        for p in self._patchers:
            p.stop()
        self.tmp.cleanup()

    def _call_snapshot(self, state, daemon, fake_assemble=True,
                       areas=None, focus=None, refresh=None,
                       query=None):
        """Hit routes_observe.snapshot() for real. With
        fake_assemble the assembler is a spy returning a minimal
        snapshot; otherwise assemble runs for real. ``areas``
        pre-populates the spatial cache; ``focus`` overrides the
        state's status focus; ``refresh`` replaces the default
        recording fake for ServerContext.get_areas. ``query``
        passes the request query (default: no ?fresh=1). Returns
        (handler, captured-kwargs, daemon, refresh-calls)."""
        if focus is not None:
            state = copy.deepcopy(state)
            state["status"]["focus"] = focus
        ctx = ServerContext(
            bus=EventBus(), client=object(), poller=None,
            daemon=daemon, token="x",
            rpc_lock=threading.RLock(),
            started=time.monotonic(), allow_raw_actions=False,
            spatial_cache={"areas": areas, "survey": None})
        collect = mock.patch.object(
            observe_mod, "collect", return_value=state)
        paused = mock.patch.object(
            read_safety_mod, "paused_read",
            side_effect=lambda _client, fn: fn())
        refresh_calls = []
        if refresh is None:
            def _fake_refresh(_self, refresh=False):
                refresh_calls.append(refresh)
                return {"areas": [], "surface_z": -1}
            refresh = _fake_refresh
        get_areas = mock.patch.object(
            ServerContext, "get_areas", refresh)
        self._patchers.extend([collect, paused, get_areas])
        collect.start()
        paused.start()
        get_areas.start()
        captured = {}
        if fake_assemble:
            def _fake(state, **kw):
                captured.update(kw)
                return {"text": "snap", "tokens": 1, "sections": {},
                        "wire_tokens": 1, "tick": 1000, "cuts": [],
                        "suggestion": "", "cost": {}}

            spy = mock.patch.object(
                assembler_mod, "assemble", side_effect=_fake)
            self._patchers.append(spy)
            spy.start()
        handler = _CaptureHandler()
        routes_observe.snapshot(ctx, handler, query or {},
                                "/v1/snapshot", None)
        return handler, captured, daemon, refresh_calls

    def _warm_http_snapshot(self, daemon):
        """Give the stub a recorded tick snapshot, so a fetch can
        reach the fresh path while the loop is running: the
        snapshot-pre-tick-guard gate 503s a loop-running fetch
        while NO tick has recorded one yet, so the no-derive pin
        below rides an explicit ?fresh=1 past a warm cache."""
        daemon._last_http_snapshot = {
            "snap": {"text": "snap", "tokens": 1, "sections": {},
                     "wire_tokens": 1, "tick": 1000, "cuts": [],
                     "suggestion": "", "cost": {}},
            "tick": 1000, "loop_tick": 5,
            "assembled_at": time.monotonic()}
        return daemon

    def _daemon(self, loop_paused, dig_site, derive=_live_derive,
                warm=None):
        return _StubDaemon(self.tmp.name, loop_paused, dig_site,
                           derive=derive, warm=warm)

    def test_loop_paused_cold_cache_derives_once(self):
        # The live bug, replayed offline: loop paused, cache cold,
        # fort loaded. The route must warm the areas once, refresh
        # the empty cache once, derive once, and pass the live
        # site to assemble.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        daemon = self._daemon(True, None)
        handler, captured, _, refresh_calls = self._call_snapshot(
            state, daemon)
        self.assertEqual(handler.status, 200)
        self.assertEqual(len(daemon.warm_calls), 1)
        self.assertEqual(refresh_calls, [True])
        self.assertEqual(len(daemon.derive_calls), 1)
        self.assertEqual(captured.get("dig_site"), LIVE_SITE)

    def test_loop_running_cold_cache_never_derives(self):
        # The tick owns the one derivation per tick: with the loop
        # running the route must NOT warm the areas, NOT refresh,
        # and NOT derive, and the cold cache rides to assemble
        # untouched (None). The fetch rides an explicit ?fresh=1
        # past a warm snapshot cache: a loop-running fetch with
        # NO tick recorded yet 503s at the snapshot-pre-tick-guard
        # gate before any of this code runs, so the no-derive pin
        # needs a fetch that reaches the fresh path.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        daemon = self._warm_http_snapshot(self._daemon(False, None))
        handler, captured, _, refresh_calls = self._call_snapshot(
            state, daemon, query={"fresh": ["1"]})
        self.assertEqual(handler.status, 200)
        self.assertEqual(daemon.warm_calls, [])
        self.assertEqual(refresh_calls, [])
        self.assertEqual(daemon.derive_calls, [])
        self.assertIsNone(captured.get("dig_site"))

    def test_loop_paused_warm_cache_rederives(self):
        # Freshness, not cold-only: with the loop paused each fetch
        # is one decision tick (the planner tick's per-tick refresh,
        # at the route), so a warm cache is re-derived and assemble
        # gets the FRESH site, never the stale cached one. A frozen
        # cache would keep reporting a site whose stage has moved
        # on (stairs dug -> upstairs -> room). The warm areas cache
        # means no refresh is needed.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        daemon = self._daemon(True, dict(STALE_SITE))
        handler, captured, _, refresh_calls = self._call_snapshot(
            state, daemon, areas=copy.deepcopy(WARM_AREAS))
        self.assertEqual(handler.status, 200)
        self.assertEqual(len(daemon.warm_calls), 1)
        self.assertEqual(refresh_calls, [])
        self.assertEqual(len(daemon.derive_calls), 1)
        self.assertEqual(captured.get("dig_site"), LIVE_SITE)

    def test_derivation_failure_keeps_cold_cache(self):
        # A failed derivation leaves the cache cold: 200, no site,
        # never a guessed site, no raise.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        daemon = self._daemon(True, None, derive=_failing_derive)
        handler, captured, _, refresh_calls = self._call_snapshot(
            state, daemon)
        self.assertEqual(handler.status, 200)
        self.assertEqual(len(daemon.warm_calls), 1)
        self.assertEqual(refresh_calls, [True])
        self.assertEqual(len(daemon.derive_calls), 1)
        self.assertIsNone(captured.get("dig_site"))

    def test_warm_failure_still_derives_and_stays_cold(self):
        # A failed areas warm (warm returns False) still refreshes
        # and still derives: the derivation early-returns None on
        # cold areas, so the snapshot is 200 with the fail-closed
        # line — exactly the pre-fix behaviour, never a guessed site.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        daemon = self._daemon(True, None, derive=_none_derive,
                              warm=_failing_warm)
        handler, captured, _, refresh_calls = self._call_snapshot(
            state, daemon)
        self.assertEqual(handler.status, 200)
        self.assertEqual(len(daemon.warm_calls), 1)
        self.assertEqual(refresh_calls, [True])
        self.assertEqual(len(daemon.derive_calls), 1)
        self.assertIsNone(captured.get("dig_site"))

    def test_no_refresh_without_fort_loaded(self):
        # Title screen, cache cold: the warm runs (cheap no-op
        # when there is nothing to warm) but no refresh — a
        # title-screen fetch must not pay a futile scan per fetch.
        # The derivation still runs (its own early return is the
        # backstop); this test pins only the warm/refresh/derive
        # counts, not the site the stub returns.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        daemon = self._daemon(True, None)
        handler, captured, _, refresh_calls = self._call_snapshot(
            state, daemon, focus="title")
        self.assertEqual(handler.status, 200)
        self.assertEqual(len(daemon.warm_calls), 1)
        self.assertEqual(refresh_calls, [])
        self.assertEqual(len(daemon.derive_calls), 1)

    def test_refresh_failure_keeps_cold_cache(self):
        # A failed refresh (scan error) leaves the cache cold: 200,
        # no site, never a guessed site, no raise — and the
        # derivation is skipped behind the same fail-closed except.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        daemon = self._daemon(True, None)

        def _boom(_self, refresh=False):
            raise RuntimeError("scan wedged")

        handler, captured, _, _ = self._call_snapshot(
            state, daemon, refresh=_boom)
        self.assertEqual(handler.status, 200)
        self.assertEqual(len(daemon.warm_calls), 1)
        self.assertEqual(daemon.derive_calls, [])
        self.assertIsNone(captured.get("dig_site"))

    def test_rendered_dig_section(self):
        # Real assemble: with the loop paused and the derivation
        # returning the live site, the Dig section names the stair.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        daemon = self._daemon(True, None)
        handler, _, _, refresh_calls = self._call_snapshot(
            state, daemon, fake_assemble=False)
        self.assertEqual(handler.status, 200)
        self.assertEqual(len(daemon.warm_calls), 1)
        self.assertEqual(refresh_calls, [True])
        self.assertEqual(len(daemon.derive_calls), 1)
        dig = handler.payload["sections"]["dig"]
        self.assertIn("(7,87,50)", dig)
        self.assertNotIn("no derived dig site", dig)

    def test_rendered_no_dig_when_loop_running(self):
        # Real assemble, loop running, dig cache cold: the
        # fail-closed line. The fetch rides an explicit ?fresh=1
        # past a warm snapshot cache (see
        # test_loop_running_cold_cache_never_derives): a
        # loop-running fetch with no tick recorded yet 503s at
        # the warming gate instead of rendering.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        daemon = self._warm_http_snapshot(self._daemon(False, None))
        handler, _, _, refresh_calls = self._call_snapshot(
            state, daemon, fake_assemble=False,
            query={"fresh": ["1"]})
        self.assertEqual(handler.status, 200)
        self.assertEqual(daemon.warm_calls, [])
        self.assertEqual(refresh_calls, [])
        self.assertEqual(daemon.derive_calls, [])
        dig = handler.payload["sections"]["dig"]
        self.assertIn("no derived dig site", dig)


if __name__ == "__main__":
    unittest.main()
