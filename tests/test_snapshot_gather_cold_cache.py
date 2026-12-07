"""Snapshot-route gather cold cache (affordance A/B re-run follow-up).

Live grounding (this track, 2026-12-06, scratch fort, pristine
337-04-08, tick 109713, loop paused — the A/B's own setup):
- BEFORE (origin/main c6d96b4, true daemon restart, loop paused):
  GET /v1/snapshot renders the Affordances section with NO gather
  line and no Gather line in the text; the journal shows zero
  gather_box_diag rows and zero decisions — _derive_gather_box
  never ran, because the fc19146 warm-up lives in _planner_tick,
  which returns at once while the loop is paused.
- AFTER (this branch, same fort, true restart): the same fetch
  renders `ready: brew, craft, carpenter, weave, gather` and
  `Gather: gather plants at [181, 159, 65, 191, 169, 65]
  (designate_gather) — 501 unmarked brewable shrubs there.`
  The journal carries exactly one gather_box_diag row:
  `levels=[65, -1] centre=(106, 97); z65: ok=True total=1061
  unmarked=1061 brewable_unmarked=501 dead=769; z-1: ok=True
  total=0 unmarked=0 brewable_unmarked=0 dead=0;
  box=(181, 159, 65, 191, 169, 65)`.
  The box/count below are those live-observed values.

Root cause (same gap class as VG-16 ghosts): the daemon's
_gather_box is warmed only inside the planner tick, so with the
loop paused the HTTP snapshot route's fresh-collect assemble only
ever sees the cold (None) cache. The fix derives once in the
route, from the just-collected state, when the loop is paused —
the fc19146 warm-up, at the route instead of the tick. One
derivation per fetch (each fetch is one decision tick in driver
mode); never derived when the loop is running (the tick owns the
one derivation per tick); a failed derivation leaves the cache
cold (no family, never a guessed box).

These tests pin the fix AT THE ROUTE, offline: a stubbed
ServerContext + a stubbed daemon (cold/warm gather cache,
loop paused/running, a spy _derive_gather_box returning the
live box) + a monkeypatched collect/paused_read. The wiring
tests spy on assembler.assemble's gather kwargs; the rendering
test lets assemble run for real and asserts the Affordances
section carries the gather family.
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

#: Live-observed on the pristine 337-04-08 fort, 2026-12-06
#: (gather_box_diag row, AFTER run): the richest 11x11 cluster
#: of unmarked brewable shrubs, and the field total.
LIVE_BOX = (181, 159, 65, 191, 169, 65)
LIVE_COUNT = 501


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
    gather cache and a spy _derive_gather_box."""

    def __init__(self, tmp, loop_paused, gather_box, gather_count,
                 derive=None):
        self.store = Store(Path(tmp) / "world.db")
        self.planner = None
        self._sites_cache = []
        self._sites_cache_at = time.monotonic()
        self._placement_cache = {}
        self._trading_cache = None
        self._ghosts_cache = []
        self._farm_plan = None
        self._loop_paused = loop_paused
        self._gather_box = gather_box
        self._gather_brewable_unmarked = gather_count
        self.derive_calls = []
        self._derive_impl = derive

    def _derive_gather_box(self, state):
        self.derive_calls.append(state)
        if self._derive_impl is not None:
            return self._derive_impl(self, state)
        self._gather_brewable_unmarked = LIVE_COUNT
        return LIVE_BOX


def _live_derive(daemon, state):
    daemon._gather_brewable_unmarked = LIVE_COUNT
    return LIVE_BOX


def _failing_derive(daemon, state):
    raise RuntimeError("probe wedged")


class GatherColdCacheRouteTests(unittest.TestCase):
    """GET /v1/snapshot derives the gather box when the loop is
    paused and the cache is cold — and only then."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._patchers = []

    def tearDown(self):
        for p in self._patchers:
            p.stop()
        self.tmp.cleanup()

    def _call_snapshot(self, state, daemon, fake_assemble=True,
                       query=None):
        """Hit routes_observe.snapshot() for real. With
        fake_assemble the assembler is a spy returning a minimal
        snapshot; otherwise assemble runs for real. ``query``
        passes the request query (default: no ?fresh=1). Returns
        (handler, captured-kwargs-or-None, daemon)."""
        ctx = ServerContext(
            bus=EventBus(), client=object(), poller=None,
            daemon=daemon, token="x",
            rpc_lock=threading.RLock(),
            started=time.monotonic(), allow_raw_actions=False,
            spatial_cache={"areas": None, "survey": None})
        collect = mock.patch.object(
            observe_mod, "collect", return_value=state)
        paused = mock.patch.object(
            read_safety_mod, "paused_read",
            side_effect=lambda _client, fn: fn())
        self._patchers.extend([collect, paused])
        collect.start()
        paused.start()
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
        return handler, captured, daemon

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

    def _daemon(self, loop_paused, gather_box, gather_count,
                derive=_live_derive):
        return _StubDaemon(self.tmp.name, loop_paused, gather_box,
                           gather_count, derive=derive)

    def test_loop_paused_cold_cache_derives_once(self):
        # The live bug, replayed offline: loop paused, cache cold.
        # The route must derive once and pass the live box + count
        # to assemble.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        daemon = self._daemon(True, None, None)
        handler, captured, _ = self._call_snapshot(state, daemon)
        self.assertEqual(handler.status, 200)
        self.assertEqual(len(daemon.derive_calls), 1)
        self.assertEqual(captured.get("gather_box"), LIVE_BOX)
        self.assertEqual(captured.get("gather_brewable_unmarked"),
                         LIVE_COUNT)

    def test_loop_running_cold_cache_never_derives(self):
        # The tick owns the one derivation per tick: with the loop
        # running the route must NOT derive, and the cold cache
        # rides to assemble untouched (None/None). The fetch rides
        # an explicit ?fresh=1 past a warm snapshot cache: a
        # loop-running fetch with NO tick recorded yet 503s at the
        # snapshot-pre-tick-guard gate before any of this code
        # runs, so the no-derive pin needs a fetch that reaches
        # the fresh path.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        daemon = self._warm_http_snapshot(
            self._daemon(False, None, None))
        handler, captured, _ = self._call_snapshot(
            state, daemon, query={"fresh": ["1"]})
        self.assertEqual(handler.status, 200)
        self.assertEqual(daemon.derive_calls, [])
        self.assertIsNone(captured.get("gather_box"))
        self.assertIsNone(captured.get("gather_brewable_unmarked"))

    def test_loop_paused_warm_cache_rederives(self):
        # Freshness, not cold-only: with the loop paused each fetch
        # is one decision tick (the planner tick's per-tick refresh,
        # at the route), so a warm cache is re-derived and assemble
        # gets the FRESH box + count, never the stale cached ones.
        # Live proof: after designate_gather marked the AFTER
        # box's shrubs, the next fetch moved the box
        # (181,159,65,191,169,65) -> (31,58,65,41,68,65) and the
        # count 501 -> 493. A frozen cache would have kept
        # reporting the picked-out box.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        daemon = self._daemon(True, (92, 17, 50, 102, 27, 50), 1199)
        handler, captured, _ = self._call_snapshot(state, daemon)
        self.assertEqual(handler.status, 200)
        self.assertEqual(len(daemon.derive_calls), 1)
        self.assertEqual(captured.get("gather_box"), LIVE_BOX)
        self.assertEqual(captured.get("gather_brewable_unmarked"),
                         LIVE_COUNT)

    def test_derivation_failure_keeps_cold_cache(self):
        # A failed derivation leaves the cache cold: 200, no
        # family inputs, never a guessed box, no raise.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        daemon = self._daemon(True, None, None,
                              derive=_failing_derive)
        handler, captured, _ = self._call_snapshot(state, daemon)
        self.assertEqual(handler.status, 200)
        self.assertEqual(len(daemon.derive_calls), 1)
        self.assertIsNone(captured.get("gather_box"))
        self.assertIsNone(captured.get("gather_brewable_unmarked"))

    def test_rendered_gather_family(self):
        # Real assemble: with the loop paused and the derivation
        # returning the live box, the Affordances section carries
        # the gather family.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        daemon = self._daemon(True, None, None)
        handler, _, _ = self._call_snapshot(state, daemon,
                                            fake_assemble=False)
        self.assertEqual(handler.status, 200)
        self.assertEqual(len(daemon.derive_calls), 1)
        aff = handler.payload["sections"]["affordances"]
        self.assertIn("gather", aff.lower())

    def test_rendered_no_gather_when_loop_running(self):
        # Real assemble, loop running, gather cache cold: no
        # gather family anywhere in the Affordances section. The
        # fetch rides an explicit ?fresh=1 past a warm snapshot
        # cache (see test_loop_running_cold_cache_never_derives):
        # a loop-running fetch with no tick recorded yet 503s at
        # the warming gate instead of rendering.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        daemon = self._warm_http_snapshot(
            self._daemon(False, None, None))
        handler, _, _ = self._call_snapshot(
            state, daemon, fake_assemble=False,
            query={"fresh": ["1"]})
        self.assertEqual(handler.status, 200)
        self.assertEqual(daemon.derive_calls, [])
        aff = handler.payload["sections"]["affordances"]
        self.assertNotIn("gather", aff.lower())


if __name__ == "__main__":
    unittest.main()
