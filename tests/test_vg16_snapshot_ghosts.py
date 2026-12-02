"""VG-16 on-demand snapshot ghosts (follow-up to VG-15 / LP-13).

Live grounding (coordinator probe, 2026-11-30 02:48 UTC, main
fort, 129-04-22 tick 126941, loop paused): GET /v1/snapshot's
attention section contradicted its own Units section — Units
listed 11 ghosts by name, but the P0 item read "Only 1 living
citizen left: Logem Uzolònul. 0 ghost(s) haunt the fort." and
no per-ghost items appeared (3 attention items total).

Root cause: routes_observe.snapshot() passed only the daemon's
``_ghosts_cache``, which starts as [] at daemon init and is only
warmed inside the daemon's tick-snapshot path. With the loop
paused and no tick yet run since the restart, the cache was
cold. The fix derives ghosts LIVE from the just-collected state
(find_ghosts reads the structural units.ghosts list, no extra
RPC) when the cache is empty, keeping the cache as the fallback
when live observation sees nothing — never a union (a ghost
laid to rest stays in the journal forever). The /v1/attention
route had the same gap (it passed no ghosts at all) and gets
the same live-first derivation from the poller's last state.

These tests pin the fix AT THE ROUTE, offline: a stubbed
ServerContext + a stubbed daemon (cold _ghosts_cache) + a
monkeypatched collect/paused_read returning the VG-15 04-22
fixture state (1 living Logem + 11 ghosts + 12 dead). The
snapshot route is hit for real and its JSON captured through a
fake handler; a spy on assembler.build_attention records the
ghosts kwarg the route actually passed, so the 11 per-ghost
items are asserted on the list the route built — the rendered
Attention text is capped (P12 split: P0/P1 items always render
in full, only P2/P3 items are capped at MAX_ATTENTION_ITEMS=8),
so only the first 6 ghost items can appear there, and the text
assertions say exactly that.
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
from dfagent_harness.slab import find_ghosts  # noqa: E402
from dfagent_harness.store import Store  # noqa: E402

#: The 11 live 04-22 ghosts (VG-15 fixture order) and the 12
#: dead-not-risen, for the never-a-dead-name assertions.
GHOST_NAMES_0422 = [
    "Olon Medtobalod", "Lòr", "Zulban", "Mestthos", "Bomrek",
    "Dastot", "Catten Tiristkol", "Mûthkat",
    "Äs Oslanlumash Vathezoddom", "Litast Aknùbònul",
    "Sazir Zozstukos Ralûthtûrdug",
]
DEAD_NAMES_0422 = [
    "Rakust Cattenaval", "Ral Dalzatolin", "Cog Letmossazir",
    "Moldath Talinnomal", "Amost Kùsushat", "Kogan Tekkudrigòth",
    "Solon Bimlegon", "Olon Melbillùbrit", "Avuz Nishzuntûr",
    "Shorast Bomrekishen", "Atîs Ginettun", "Kikrost Ingishkonad",
]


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
    """The daemon surface the snapshot route touches: a real
    Store on a temp path (assemble diffs + trends against it),
    warm sites/placement caches (no derivation, no RPC), no
    planner, no trading cache, and a settable _ghosts_cache."""

    def __init__(self, tmp, ghosts_cache):
        self.store = Store(Path(tmp) / "world.db")
        self.planner = None
        self._sites_cache = []
        self._sites_cache_at = time.monotonic()
        self._placement_cache = {}
        self._trading_cache = None
        self._ghosts_cache = ghosts_cache


class _StubPoller:
    """The poller surface the attention route touches."""

    def __init__(self, last_state):
        self.last_state = last_state
        self.detector = None


def _p0_item(items):
    for it in items:
        if it.get("kind") == "last_living_citizen":
            return it
    return None


class RouteGhostsTests(unittest.TestCase):
    """_route_ghosts: live first, cache fallback, never a union."""

    def test_live_first(self):
        state = _state_0422_with_dead()
        self.assertEqual(
            [g["id"] for g in routes_observe._route_ghosts(
                state, None)],
            [g["id"] for g in find_ghosts(state)])
        self.assertEqual(
            len(routes_observe._route_ghosts(state, None)), 11)

    def test_live_wins_over_stale_cache(self):
        # A ghost laid to rest stays in the journal forever: the
        # stale cached name must NOT ride along with the live 11.
        state = _state_0422_with_dead()
        daemon = mock.Mock()
        daemon._ghosts_cache = [
            {"id": 9999, "name": "Stale Ghost", "race": None,
             "pos": None}]
        ghosts = routes_observe._route_ghosts(state, daemon)
        self.assertEqual(len(ghosts), 11)
        self.assertNotIn("Stale Ghost",
                         [g.get("name") for g in ghosts])

    def test_cache_fallback_when_live_empty(self):
        state = _state_0422_with_dead()
        state["units"]["ghosts"] = []
        daemon = mock.Mock()
        daemon._ghosts_cache = [
            {"id": None, "name": "Olon Medtobalod", "race": None,
             "pos": None}]
        self.assertEqual(
            routes_observe._route_ghosts(state, daemon),
            daemon._ghosts_cache)

    def test_both_empty(self):
        state = _state_0422_with_dead()
        state["units"]["ghosts"] = []
        self.assertEqual(
            routes_observe._route_ghosts(state, None), [])
        daemon = mock.Mock()
        daemon._ghosts_cache = []
        self.assertEqual(
            routes_observe._route_ghosts(state, daemon), [])

    def test_malformed_table(self):
        # Malformed input degrades to no ghosts, never a raise.
        cases = [
            (None, None),
            ("Logem", None),
            ({}, None),
            ({"units": "not a dict"}, None),
            ({"units": {"ghosts": "not a list"}}, None),
            ({"units": {"ghosts": ["junk"]}}, None),
        ]
        for state, daemon in cases:
            self.assertEqual(
                routes_observe._route_ghosts(state, daemon), [],
                f"state={state!r}")
        # A non-list cache reads as absent, never a raise.
        state = _state_0422_with_dead()
        state["units"]["ghosts"] = []
        daemon = mock.Mock()
        daemon._ghosts_cache = "junk"
        self.assertEqual(
            routes_observe._route_ghosts(state, daemon), [])
        # A daemon with no _ghosts_cache attribute at all.
        self.assertEqual(
            routes_observe._route_ghosts(state, object()), [])


class SnapshotRouteTests(unittest.TestCase):
    """GET /v1/snapshot with a cold daemon cache."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._patchers = []

    def tearDown(self):
        for p in self._patchers:
            p.stop()
        self.tmp.cleanup()

    def _call_snapshot(self, state, ghosts_cache):
        """Hit routes_observe.snapshot() for real: collect returns
        the fixture state, paused_read calls through, and a spy
        on assembler.build_attention records the ghosts kwarg the
        route actually passed (and the full item list it built).
        Returns (handler, spy)."""
        daemon = _StubDaemon(self.tmp.name, ghosts_cache)
        ctx = ServerContext(
            bus=EventBus(), client=object(), poller=None,
            daemon=daemon, token="t",
            rpc_lock=threading.RLock(),
            started=time.monotonic(), allow_raw_actions=False,
            spatial_cache={"areas": None, "survey": None})
        collect = mock.patch.object(
            observe_mod, "collect", return_value=state)
        paused = mock.patch.object(
            read_safety_mod, "paused_read",
            side_effect=lambda _client, fn: fn())
        seen: dict[str, object] = {}
        real_build = assembler_mod.build_attention

        def _recording(*args, **kwargs):
            out = real_build(*args, **kwargs)
            seen["ghosts"] = kwargs.get("ghosts")
            seen["items"] = out
            return out

        spy = mock.patch.object(
            assembler_mod, "build_attention",
            side_effect=_recording)
        self._patchers.extend([collect, paused, spy])
        collect.start()
        paused.start()
        spy.start()
        handler = _CaptureHandler()
        routes_observe.snapshot(ctx, handler, {}, "/v1/snapshot",
                                None)
        return handler, seen

    def test_cold_cache_live_ghosts(self):
        # The live bug, replayed offline: cold cache, 11 ghosts
        # in the state. The route must pass the live 11 to
        # assemble, the P0 item must read "11 ghost(s)", and all
        # 11 per-ghost items must be in the built list.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        handler, seen = self._call_snapshot(state, [])
        self.assertEqual(handler.status, 200)
        passed = seen["ghosts"]
        self.assertEqual(len(passed), 11)
        self.assertEqual([g["id"] for g in passed],
                         [g["id"] for g in find_ghosts(state)])
        items = seen["items"]
        p0 = _p0_item(items)
        self.assertIsNotNone(p0)
        self.assertIn("Only 1 living citizen left", p0["text"])
        self.assertIn("Logem Uzolònul", p0["text"])
        self.assertIn("11 ghost(s)", p0["text"])
        ghost_items = [it for it in items
                       if it.get("kind") == "ghost"]
        self.assertEqual(len(ghost_items), 11)
        seen = " ".join(it["text"] for it in ghost_items)
        for name in GHOST_NAMES_0422:
            self.assertIn(name, seen)
        for name in DEAD_NAMES_0422:
            self.assertNotIn(name, seen)
        # The rendered Attention text agrees with Units now: P0
        # reads 11, never 0.
        att_text = handler.payload["sections"]["attention"]
        self.assertIn("11 ghost(s)", att_text)
        self.assertNotIn("0 ghost(s)", att_text)
        self.assertIn("GHOST: Olon Medtobalod", att_text)
        self.assertIn("GHOST: Dastot", att_text)
        # Throughput step E (P12): the 8-item cap applies only
        # to P2/P3 — P0/P1 items render in full — so the 11th
        # ghost now fits the render too (before the split it was
        # cut by the flat cap while still in the built list).
        self.assertIn("Sazir Zozstukos Ralûthtûrdug", att_text)
        # Units still lists all 11, so the two sections agree.
        units_text = handler.payload["sections"]["units"]
        self.assertIn("Ghosts (11):", units_text)

    def test_live_wins_over_stale_cache_no_union(self):
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        cache = [{"id": 9999, "name": "Stale Ghost", "race": None,
                  "pos": None}]
        handler, seen = self._call_snapshot(state, cache)
        self.assertEqual(handler.status, 200)
        self.assertEqual(len(seen["ghosts"]), 11)
        items = seen["items"]
        self.assertIn("11 ghost(s)", _p0_item(items)["text"])
        self.assertNotIn(
            "Stale Ghost",
            " ".join(it["text"] for it in items))

    def test_live_empty_cache_fallback(self):
        # No structural ghosts in the state (older collect):
        # the journal-seeded cache names are used, unchanged.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        state["units"]["ghosts"] = []
        cache = [{"id": None, "name": "Olon Medtobalod",
                  "race": None, "pos": None}]
        handler, seen = self._call_snapshot(state, cache)
        self.assertEqual(handler.status, 200)
        self.assertEqual(seen["ghosts"], cache)
        items = seen["items"]
        self.assertIn("1 ghost(s)", _p0_item(items)["text"])
        ghost_items = [it for it in items
                       if it.get("kind") == "ghost"]
        self.assertEqual(len(ghost_items), 1)
        self.assertIn("Olon Medtobalod", ghost_items[0]["text"])

    def test_both_empty_no_raise(self):
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        state["units"]["ghosts"] = []
        handler, seen = self._call_snapshot(state, [])
        self.assertEqual(handler.status, 200)
        self.assertEqual(seen["ghosts"], [])
        items = seen["items"]
        self.assertIn("0 ghost(s)", _p0_item(items)["text"])
        self.assertEqual([it for it in items
                          if it.get("kind") == "ghost"], [])

    def test_malformed_ghosts_no_raise(self):
        # A non-list structural ghosts value reads as no live
        # ghosts (find_ghosts), so the empty cache is the
        # fallback: 200, P0 reads 0, no raise.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        state["units"]["ghosts"] = "not a list"
        handler, seen = self._call_snapshot(state, [])
        self.assertEqual(handler.status, 200)
        self.assertEqual(seen["ghosts"], [])
        self.assertIn("0 ghost(s)",
                      _p0_item(seen["items"])["text"])
        # A non-list cache reads as absent, never a raise.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        state["units"]["ghosts"] = []
        handler, seen = self._call_snapshot(state, "junk")
        self.assertEqual(handler.status, 200)
        self.assertEqual(seen["ghosts"], [])
        # Malformed entries in the structural list are skipped
        # by find_ghosts; the well-formed ghost still rides.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        state["units"]["ghosts"] = [
            "junk",
            {"id": 5409, "name": "Olon Medtobalod",
             "race": "Dwarf", "pos": [100, 100, 175]}]
        handler, seen = self._call_snapshot(state, [])
        self.assertEqual(handler.status, 200)
        self.assertEqual(len(seen["ghosts"]), 1)
        self.assertIn("1 ghost(s)",
                      _p0_item(seen["items"])["text"])


class AttentionRouteTests(unittest.TestCase):
    """GET /v1/attention: same live-first derivation from the
    poller's last state (it used to pass no ghosts at all)."""

    def _call_attention(self, state, ghosts_cache, daemon="mock"):
        if daemon == "mock":
            daemon = mock.Mock()
            daemon._ghosts_cache = ghosts_cache
        ctx = ServerContext(
            bus=EventBus(), client=None,
            poller=_StubPoller(state), daemon=daemon, token="t",
            rpc_lock=threading.RLock(),
            started=time.monotonic(), allow_raw_actions=False,
            spatial_cache={"areas": None, "survey": None})
        handler = _CaptureHandler()
        routes_observe.attention(ctx, handler, {}, "/v1/attention",
                                 None)
        return handler

    def test_live_ghosts(self):
        # The attention route returns the full item list (no
        # 8-item render cap), so all 11 per-ghost items are in
        # the JSON — and the P0 fires second, after the
        # breaking-point P1 (ordering unchanged, out of scope).
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        handler = self._call_attention(state, [])
        self.assertEqual(handler.status, 200)
        items = handler.payload["attention"]
        p0 = _p0_item(items)
        self.assertIsNotNone(p0)
        self.assertIn("11 ghost(s)", p0["text"])
        self.assertEqual(items[1], p0)
        ghost_items = [it for it in items
                       if it.get("kind") == "ghost"]
        self.assertEqual(len(ghost_items), 11)
        seen = " ".join(it["text"] for it in ghost_items)
        for name in GHOST_NAMES_0422:
            self.assertIn(name, seen)
        for name in DEAD_NAMES_0422:
            self.assertNotIn(name, seen)

    def test_cache_fallback_and_no_daemon(self):
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        state["units"]["ghosts"] = []
        cache = [{"id": None, "name": "Olon Medtobalod",
                  "race": None, "pos": None}]
        handler = self._call_attention(state, cache)
        self.assertEqual(handler.status, 200)
        items = handler.payload["attention"]
        self.assertIn("1 ghost(s)", _p0_item(items)["text"])
        self.assertEqual(len([it for it in items
                              if it.get("kind") == "ghost"]), 1)
        # No daemon at all: live ghosts still derive from the
        # poller's last state.
        handler = self._call_attention(
            _state_0422_with_dead(logem=LOGEM_BREAKING), [],
            daemon=None)
        self.assertEqual(handler.status, 200)
        self.assertIn("11 ghost(s)",
                      _p0_item(handler.payload["attention"])["text"])

    def test_both_empty_and_malformed_no_raise(self):
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        state["units"]["ghosts"] = []
        handler = self._call_attention(state, [])
        self.assertEqual(handler.status, 200)
        self.assertIn("0 ghost(s)",
                      _p0_item(handler.payload["attention"])["text"])
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        state["units"]["ghosts"] = "not a list"
        handler = self._call_attention(state, [])
        self.assertEqual(handler.status, 200)
        self.assertIn("0 ghost(s)",
                      _p0_item(handler.payload["attention"])["text"])

    def test_no_poller_state_still_503(self):
        ctx = ServerContext(
            bus=EventBus(), client=None,
            poller=_StubPoller(None), daemon=None, token="t",
            rpc_lock=threading.RLock(),
            started=time.monotonic(), allow_raw_actions=False,
            spatial_cache={"areas": None, "survey": None})
        handler = _CaptureHandler()
        routes_observe.attention(ctx, handler, {}, "/v1/attention",
                                 None)
        self.assertEqual(handler.status, 503)
        self.assertEqual(handler.payload["error"]["code"],
                         "NO_POLLER_STATE")


if __name__ == "__main__":
    unittest.main()
