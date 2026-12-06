"""Poisoned empty areas cache (2026-12-06, offline, fake client).

The start-time areas warm can POISON the cache: run before any
fort is loaded, get_areas caches the empty derivation (0 areas,
surface_z -1) as a truthy dict, and every truthiness check reads
it as warm forever — the dig-site track proved it live
(GET /v1/areas returned the cached 0 areas in 1.4 s;
?refresh=true re-scanned in 19 s and found 29 areas,
surface_z 65). These tests pin the shared fix:

* spatial.areas_cache_usable: an empty areas list is warm ONLY
  when the derivation ran with a fort loaded (fort_loaded
  stamp); a non-empty list is always warm; anything else is
  poison (cold).
* ServerContext.get_areas: a poisoned cache re-derives exactly
  once, and only when a fort is loaded now — a title-screen
  fetch returns the cached empty derivation, never a scan.
* Daemon._warm_areas / _derive_sites / get_placement /
  _derive_dig_site: an empty list triggers the warm (or the
  early None), never a no-op on the poisoned dict.
* _warm_areas does not WRITE the poison: with no fort loaded it
  skips the warm instead of scanning a title screen.
"""

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_derive_sites import (  # noqa: E402
    _FakeClientPausable,
    _FakeServer,
    _areas_dict,
    _daemon,
    _state,
)

from dfagent_harness import spatial  # noqa: E402
from dfagent_harness.daemon import Daemon, DaemonConfig  # noqa: E402
from dfagent_harness.server.context import ServerContext  # noqa: E402


def _poisoned():
    """The cached empty derivation a start-time warm writes."""
    return {"areas": [], "surface_z": -1, "graph": {},
            "fort_loaded": False}


def _legit_empty():
    """A derivation that ran with a fort loaded and found 0 areas."""
    return {"areas": [], "surface_z": 175, "graph": {},
            "fort_loaded": True}


class AreasCacheUsableTests(unittest.TestCase):
    def test_truth_table(self):
        self.assertFalse(spatial.areas_cache_usable(None))
        self.assertFalse(spatial.areas_cache_usable({}))
        self.assertFalse(spatial.areas_cache_usable({"areas": []}))
        self.assertFalse(spatial.areas_cache_usable(_poisoned()))
        self.assertFalse(
            spatial.areas_cache_usable(
                {"areas": [], "surface_z": -1}))
        self.assertTrue(spatial.areas_cache_usable(_legit_empty()))
        self.assertTrue(
            spatial.areas_cache_usable(
                {"areas": [{"id": "area_0001"}], "surface_z": 65}))
        self.assertTrue(
            spatial.areas_cache_usable(
                {"areas": [{"id": "area_0001"}],
                 "fort_loaded": False}))
        self.assertFalse(spatial.areas_cache_usable("areas"))
        self.assertFalse(spatial.areas_cache_usable([]))


class _FakeDaemon:
    """ServerContext.daemon stand-in: fort probe + store."""

    def __init__(self, loaded):
        self._loaded = loaded
        self.probe_calls = 0
        self.store = mock.Mock()
        self.store.earliest_unit_z.return_value = None

    def _fort_loaded_now(self):
        self.probe_calls += 1
        focus = ("dwarfmode/Default" if self._loaded else "title")
        return self._loaded, focus


def _fresh_areas():
    return {"areas": [{"id": "area_0001", "kind": "surface"}],
            "surface_z": 65, "graph": {}}


class GetAreasPoisonTests(unittest.TestCase):
    """ServerContext.get_areas against a poisoned cache."""

    def _ctx(self, daemon, cached):
        ctx = ServerContext(
            bus=mock.Mock(), client=mock.Mock(), poller=None,
            daemon=daemon, token="test-token",
            rpc_lock=threading.RLock(), started=0.0,
            allow_raw_actions=False)
        ctx.spatial_cache["areas"] = cached
        return ctx

    def _patch_derive(self, focus="dwarfmode/Default"):
        """Fake the derivation: collect/scan/derive + passthrough read."""
        state = {"status": {"focus": focus},
                 "buildings": {"list": []},
                 "units": {"citizens": []}, "map": {}}
        collect = mock.patch(
            "dfagent_harness.observe.collect", return_value=state)
        scan = mock.patch(
            "dfagent_harness.spatial.scan_blocks",
            return_value={"x_blocks": 12, "y_blocks": 12,
                          "z_count": 197, "open": set()})
        derive = mock.patch(
            "dfagent_harness.spatial.derive_areas",
            side_effect=lambda s, sc, embark_z=None: _fresh_areas())
        paused = mock.patch(
            "dfagent_harness.read_safety.paused_read",
            side_effect=lambda client, fn: fn())
        patchers = (collect, scan, derive, paused)
        mocks = tuple(p.start() for p in patchers)
        return mocks, patchers

    def test_poisoned_fort_loaded_rederives_once(self):
        daemon = _FakeDaemon(True)
        ctx = self._ctx(daemon, _poisoned())
        mocks, patches = self._patch_derive()
        try:
            first = ctx.get_areas()
            second = ctx.get_areas()
        finally:
            for p in patches:
                p.stop()
        self.assertEqual(len(first["areas"]), 1)
        self.assertIs(first, second, "second call must hit the healed cache")
        self.assertIs(ctx.spatial_cache["areas"], first)
        self.assertTrue(first["fort_loaded"])

    def test_poisoned_no_fort_returns_cached_without_scan(self):
        daemon = _FakeDaemon(False)
        ctx = self._ctx(daemon, _poisoned())
        mocks, patches = self._patch_derive()
        derive = mocks[2]
        try:
            first = ctx.get_areas()
            second = ctx.get_areas()
        finally:
            for p in patches:
                p.stop()
        self.assertEqual(first["areas"], [])
        self.assertIs(first, second)
        derive.assert_not_called()
        self.assertEqual(daemon.probe_calls, 2,
                         "one cheap focus probe per call, never a scan")

    def test_poisoned_no_daemon_returns_cached_without_scan(self):
        ctx = self._ctx(None, _poisoned())
        mocks, patches = self._patch_derive()
        derive = mocks[2]
        try:
            self.assertEqual(ctx.get_areas()["areas"], [])
        finally:
            for p in patches:
                p.stop()
        derive.assert_not_called()

    def test_poisoned_probe_failure_returns_cached_without_scan(self):
        daemon = _FakeDaemon(True)
        daemon._fort_loaded_now = mock.Mock(
            side_effect=RuntimeError("RPC down"))
        ctx = self._ctx(daemon, _poisoned())
        mocks, patches = self._patch_derive()
        derive = mocks[2]
        try:
            self.assertEqual(ctx.get_areas()["areas"], [])
        finally:
            for p in patches:
                p.stop()
        derive.assert_not_called()

    def test_poisoned_probe_unknown_returns_cached_without_scan(self):
        daemon = _FakeDaemon(None)
        ctx = self._ctx(daemon, _poisoned())
        mocks, patches = self._patch_derive()
        derive = mocks[2]
        try:
            self.assertEqual(ctx.get_areas()["areas"], [])
        finally:
            for p in patches:
                p.stop()
        derive.assert_not_called()

    def test_legit_empty_never_rescans(self):
        daemon = _FakeDaemon(True)
        ctx = self._ctx(daemon, _legit_empty())
        mocks, patches = self._patch_derive()
        derive = mocks[2]
        try:
            out = ctx.get_areas()
        finally:
            for p in patches:
                p.stop()
        self.assertEqual(out["areas"], [])
        derive.assert_not_called()
        self.assertEqual(daemon.probe_calls, 0,
                         "a usable cache needs no fort probe")

    def test_nonempty_cache_needs_no_probe_or_scan(self):
        daemon = _FakeDaemon(True)
        ctx = self._ctx(daemon, _fresh_areas())
        mocks, patches = self._patch_derive()
        derive = mocks[2]
        try:
            out = ctx.get_areas()
        finally:
            for p in patches:
                p.stop()
        self.assertEqual(len(out["areas"]), 1)
        derive.assert_not_called()
        self.assertEqual(daemon.probe_calls, 0)

    def test_fresh_derive_stamps_fort_loaded(self):
        for focus, want in (("dwarfmode/Default", True),
                            ("title", False),
                            ("dfhack/lua/something", False)):
            daemon = _FakeDaemon(True)
            ctx = self._ctx(daemon, None)
            mocks, patches = self._patch_derive(focus=focus)
            try:
                out = ctx.get_areas()
            finally:
                for p in patches:
                    p.stop()
            self.assertIs(out["fort_loaded"], want,
                          f"focus {focus!r} must stamp {want}")

    def test_refresh_bypasses_poisoned_cache(self):
        daemon = _FakeDaemon(False)
        ctx = self._ctx(daemon, _poisoned())
        mocks, patches = self._patch_derive()
        derive = mocks[2]
        try:
            out = ctx.get_areas(refresh=True)
        finally:
            for p in patches:
                p.stop()
        self.assertEqual(len(out["areas"]), 1)
        derive.assert_called_once()


class WarmAreasPoisonTests(unittest.TestCase):
    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
        daemon.server = mock.Mock()
        daemon.server.spatial_cache = {"areas": None}
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def test_warm_poisoned_fort_loaded_rewarms(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server.spatial_cache = {"areas": _poisoned()}
            daemon.server.get_areas = mock.Mock(
                return_value=_fresh_areas())
            daemon._fort_loaded_now = mock.Mock(
                return_value=(True, "dwarfmode/Default"))
            try:
                self.assertTrue(daemon._warm_areas())
                daemon.server.get_areas.assert_called_once()
                warmed = [e for e in daemon.journal.recent_events()
                          if e["kind"] == "areas_warmed"]
                self.assertEqual(len(warmed), 1)
                self.assertIn("1 areas", warmed[0]["detail"])
            finally:
                self._close(daemon)

    def test_warm_poisoned_no_fort_skips_without_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server.spatial_cache = {"areas": _poisoned()}
            daemon.server.get_areas = mock.Mock(
                return_value=_fresh_areas())
            daemon._fort_loaded_now = mock.Mock(
                return_value=(False, "title"))
            try:
                self.assertFalse(daemon._warm_areas())
                daemon.server.get_areas.assert_not_called()
                self.assertEqual(
                    daemon.server.spatial_cache["areas"], _poisoned())
            finally:
                self._close(daemon)

    def test_warm_legit_empty_is_noop(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server.spatial_cache = {"areas": _legit_empty()}
            daemon.server.get_areas = mock.Mock()
            try:
                self.assertTrue(daemon._warm_areas())
                daemon.server.get_areas.assert_not_called()
                self.assertEqual(daemon.journal.recent_events(), [])
            finally:
                self._close(daemon)


class TickPathPoisonTests(unittest.TestCase):
    """_derive_sites / get_placement warm on a poisoned cache."""

    def test_derive_sites_warms_on_poisoned_cache(self):
        server = _FakeServer(_areas_dict())
        server.spatial_cache = {"areas": _poisoned()}
        d = _daemon(server, _FakeClientPausable())
        out = d._derive_sites(_state())
        self.assertEqual(server.warm_calls, 1,
                         "poisoned cache must trigger one areas warm")
        self.assertIsNotNone(out, "warmed derivation must return sites")
        self.assertTrue(out["workshop_sites"])

    def test_get_placement_warms_on_poisoned_cache(self):
        server = _FakeServer(_areas_dict())
        server.spatial_cache = {"areas": _poisoned()}
        d = _daemon(server, _FakeClientPausable())
        with mock.patch(
                "dfagent_harness.observe.collect",
                return_value=_state()), mock.patch(
                "dfagent_harness.read_safety.paused_read",
                side_effect=lambda client, fn: fn()):
            out = d.get_placement("workshop", 3, 3)
        self.assertEqual(server.warm_calls, 1,
                         "poisoned cache must trigger one areas warm")
        self.assertTrue(out["sites"], "warmed query must return sites")

    def test_derive_dig_site_poisoned_returns_none_early(self):
        server = _FakeServer(_areas_dict())
        server.spatial_cache = {"areas": _poisoned()}
        d = _daemon(server, _FakeClientPausable())
        with mock.patch.object(
                Daemon, "_ground_levels") as ground:
            out = d._derive_dig_site(_state())
        self.assertIsNone(out)
        ground.assert_not_called()
        self.assertEqual(server.warm_calls, 0,
                         "dig derivation never warms on its own")


if __name__ == "__main__":
    unittest.main()
